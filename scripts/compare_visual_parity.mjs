import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { createRequire } from 'node:module';
import { compareDomOracles, extractDomOracle } from './extract_dom_oracle.mjs';
import { preparePage, resolveChromiumExecutable, startStaticServer } from './capture_visual_baselines.mjs';
import { ROUTE_CATALOG, SMOKE_ROUTE_PATHS, SMOKE_VIEWPORTS, VIEWPORTS } from '../tests/visual/fixtures.mjs';

const require = createRequire(new URL('../frontend/package.json', import.meta.url));
const { chromium } = require('playwright');
const { ODiffServer } = require('odiff-bin');
const pixelmatchModule = require('pixelmatch');
const pixelmatch = pixelmatchModule.default || pixelmatchModule;
const { PNG } = require('pngjs');

const REPO_ROOT = path.resolve(new URL('..', import.meta.url).pathname);
const BASELINES_DIR = path.join(REPO_ROOT, 'tests', 'visual', 'baselines');
const PNG_DIR = path.join(BASELINES_DIR, 'png');
const DOM_DIR = path.join(BASELINES_DIR, 'dom');
const DIFF_MANIFEST_PATH = path.join(REPO_ROOT, 'tests', 'visual', 'diff_manifest.json');

function parseArgs(argv) {
  const args = { smoke: false, dist: null, url: null, outDir: null };
  for (let i = 0; i < argv.length; i += 1) {
    const token = argv[i];
    if (token === '--smoke') args.smoke = true;
    else if (token === '--dist') args.dist = argv[++i];
    else if (token === '--url') args.url = argv[++i];
    else if (token === '--out') args.outDir = argv[++i];
  }
  return args;
}

function getIgnoreSelectorsForRoute(diffManifest, routePath) {
  const selectors = [];
  for (const entry of diffManifest.intentionalChanges || []) {
    if (entry.routes.includes('*') || entry.routes.includes(routePath)) {
      selectors.push(...(entry.selectors || []));
    }
  }
  return selectors;
}

function getIgnoreRegions(diffManifest, routePath, baseOracle, viewport) {
  const textPrefixes = [];
  for (const entry of diffManifest.intentionalChanges || []) {
    if (!entry.maskPixels) continue;
    if (!entry.routes.includes('*') && !entry.routes.includes(routePath)) continue;
    for (const sel of entry.selectors || []) {
      if (sel.startsWith('text:')) textPrefixes.push(sel.slice(5));
    }
  }
  if (textPrefixes.length === 0) return [];
  const regions = [];
  for (const element of Object.values(baseOracle?.elements || {})) {
    if (!element?.rect || !element.text) continue;
    if (!textPrefixes.some((prefix) => element.text.includes(prefix))) continue;
    const x1 = Math.max(0, Math.floor(element.rect.x));
    const y1 = Math.max(0, Math.floor(element.rect.y));
    const x2 = Math.min(viewport.width, Math.ceil(element.rect.x + element.rect.width));
    const y2 = Math.min(viewport.height, Math.ceil(element.rect.y + element.rect.height));
    if (x2 > x1 && y2 > y1) regions.push({ x1, y1, x2, y2 });
  }
  return regions;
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

function selectJobs(smoke) {
  const routes = smoke
    ? ROUTE_CATALOG.filter((r) => !r.dialog && SMOKE_ROUTE_PATHS.includes(r.path))
    : ROUTE_CATALOG;
  const viewports = smoke
    ? VIEWPORTS.filter((v) => SMOKE_VIEWPORTS.includes(v.label))
    : VIEWPORTS;
  const jobs = [];
  for (const route of routes) {
    const states = smoke ? ['populated'] : route.states;
    for (const state of states) {
      for (const viewport of viewports) {
        jobs.push({ route, state, viewport });
      }
    }
  }
  return jobs;
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  if (!args.dist && !args.url) {
    console.error('Usage: node scripts/compare_visual_parity.mjs (--dist <dir> | --url <baseUrl>) [--smoke] [--out <diffDir>]');
    process.exitCode = 2;
    return;
  }

  const diffManifest = JSON.parse(await fs.readFile(DIFF_MANIFEST_PATH, 'utf8'));
  const tolerancePx = diffManifest.tolerancePx ?? 0.5;
  const executablePath = await resolveChromiumExecutable();
  const tempDir = await fs.mkdtemp(path.join(os.tmpdir(), 'kw-visual-parity-'));
  const outDir = args.outDir ? path.resolve(args.outDir) : path.join(tempDir, 'diffs');
  await fs.mkdir(outDir, { recursive: true });

  const staticServer = args.dist ? await startStaticServer(path.resolve(args.dist)) : null;
  const baseUrl = staticServer ? staticServer.baseUrl : args.url.replace(/\/+$/, '');
  const browser = await chromium.launch({
    executablePath,
    headless: true,
    args: ['--font-render-hinting=none', '--disable-lcd-text'],
  });
  const odiffServer = new ODiffServer();
  const jobs = selectJobs(args.smoke);
  const results = [];
  let failures = 0;

  try {
    for (const { route, state, viewport } of jobs) {
      const key = `${route.slug}__${state}__${viewport.label}`;
      const basePng = path.join(PNG_DIR, `${key}.png`);
      const baseDomPath = path.join(DOM_DIR, `${key}.json`);
      const candidatePng = path.join(tempDir, `${key}.png`);
      const diffPng = path.join(outDir, `${key}.diff.png`);

      const context = await browser.newContext({
        viewport: { width: viewport.width, height: viewport.height },
        deviceScaleFactor: 1,
        reducedMotion: 'reduce',
        timezoneId: 'America/Denver',
        locale: 'en-US',
      });

      let cleanupMocks = () => {};
      try {
        const prepared = await preparePage(context, { baseUrl, route, state, viewport });
        cleanupMocks = prepared.cleanupMocks;
        const { page, consoleErrors, pageErrors } = prepared;
        await page.screenshot({ path: candidatePng, fullPage: false, animations: 'disabled' });
        const candidateOracle = await extractDomOracle(page);

        const baseOracle = JSON.parse(await fs.readFile(baseDomPath, 'utf8'));
        const ignoreSelectors = getIgnoreSelectorsForRoute(diffManifest, route.path);
        const domResult = compareDomOracles(baseOracle, candidateOracle, { tolerancePx, ignoreSelectors });
        const ignoreRegions = getIgnoreRegions(diffManifest, route.path, baseOracle, viewport);

        const odiffResult = await odiffServer.compare(basePng, candidatePng, diffPng, {
          failOnLayoutDiff: true,
          antialiasing: true,
          ...(ignoreRegions.length > 0 ? { ignoreRegions } : {}),
        });

        let pixelFallback = null;
        if (!odiffResult.match) {
          pixelFallback = await emitPixelmatchDiff(basePng, candidatePng, diffPng);
        }

        const passed = domResult.match && odiffResult.match && consoleErrors.length === 0 && pageErrors.length === 0;
        if (!passed) failures += 1;

        results.push({
          key,
          passed,
          domDiffCount: domResult.diffCount,
          domIgnoredCount: domResult.ignoredCount,
          odiffMatch: odiffResult.match,
          odiffReason: odiffResult.match ? null : odiffResult.reason,
          pixelFallback,
          consoleErrorCount: consoleErrors.length,
          pageErrorCount: pageErrors.length,
        });
      } finally {
        cleanupMocks();
        await context.close().catch(() => {});
      }
    }
  } finally {
    odiffServer.stop();
    await browser.close();
    if (staticServer) await staticServer.close();
    if (!args.outDir && failures === 0) {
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

await main();
