import { execFileSync, spawn, spawnSync } from 'node:child_process';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { parseArgs } from 'node:util';
import { createFlociServer } from './floci_local_server.mjs';
import { FLOCI_DIST_CHECKS, verifyDistBuildConfig } from '../tests/visual/harness.mjs';
import { ROUTE_CATALOG, SMOKE_ROUTE_PATHS } from '../tests/visual/route_catalog.mjs';

const REPO_ROOT = path.resolve(import.meta.dirname, '..');
const FLOCI_ENV_DIR = path.join(REPO_ROOT, 'tofu', 'application', 'environments', 'floci');
const SEED_SCRIPT = path.join(REPO_ROOT, 'scripts', 'seed_visual_floci.py');
const COMPARE_SCRIPT = path.join(REPO_ROOT, 'scripts', 'compare_visual_parity.mjs');
const DEFAULT_ENDPOINT = 'http://localhost:4566';

const EMPTY_MODE_BY_SLUG = {
  'public-order': 'empty-leaf',
  'scouts-orders': 'empty-leaf',
  'scouts-summary': 'empty-leaf',
  'scouts-reports': 'empty-leaf',
  'catalog-preview': 'empty-leaf',
  'admin-user-data': 'empty-leaf',
  'scouts-campaigns': 'empty-campaigns',
  catalogs: 'empty-campaigns',
  admin: 'empty-campaigns',
  scouts: 'empty-root',
  'create-campaign': 'empty-root',
};

const POPULATED_STATES = ['populated', 'loading', 'error'];

function parseCliArgs(argv) {
  return parseArgs({
    args: argv,
    strict: true,
    allowPositionals: false,
    options: {
      smoke: { type: 'boolean', default: false },
      out: { type: 'string' },
      route: { type: 'string' },
      state: { type: 'string' },
      viewport: { type: 'string' },
      port: { type: 'string', default: '4173' },
      dist: { type: 'string', default: 'frontend/dist' },
    },
  }).values;
}

function splitFilter(raw) {
  if (!raw) return null;
  return new Set(
    raw
      .split(',')
      .map((part) => part.trim())
      .filter(Boolean),
  );
}

function readTofuOutputsJson() {
  const raw = execFileSync(
    'tofu',
    [`-chdir=${FLOCI_ENV_DIR}`, 'output', '-json'],
    { encoding: 'utf8' },
  );
  const parsed = JSON.parse(raw);
  const outputs = {};
  for (const [key, entry] of Object.entries(parsed)) {
    if (entry && typeof entry === 'object' && entry.value !== null && entry.value !== undefined) {
      outputs[key] = String(entry.value).trim();
    }
  }
  return outputs;
}

export function resolveFlociStackConfig({ env = process.env, readTofuOutputs = readTofuOutputsJson } = {}) {
  let apiId = env.FLOCI_REST_API_ID?.trim() || '';
  let cognitoUserPoolId = env.FLOCI_COGNITO_USER_POOL_ID?.trim() || '';
  let cognitoClientId = env.FLOCI_COGNITO_CLIENT_ID?.trim() || '';
  if (!apiId || !cognitoUserPoolId || !cognitoClientId) {
    const outputs = readTofuOutputs();
    apiId = apiId || outputs.rest_api_id?.trim() || '';
    cognitoUserPoolId = cognitoUserPoolId || outputs.cognito_user_pool_id?.trim() || '';
    cognitoClientId = cognitoClientId || outputs.cognito_client_id?.trim() || '';
  }
  if (!apiId) {
    throw new Error('FLOCI_REST_API_ID is not set and tofu output rest_api_id returned empty.');
  }
  if (!cognitoUserPoolId) {
    throw new Error('FLOCI_COGNITO_USER_POOL_ID is not set and tofu output cognito_user_pool_id returned empty.');
  }
  if (!cognitoClientId) {
    throw new Error('FLOCI_COGNITO_CLIENT_ID is not set and tofu output cognito_client_id returned empty.');
  }
  return { apiId, cognitoUserPoolId, cognitoClientId };
}

export function buildFlociDistChecks({ cognitoUserPoolId, cognitoClientId }) {
  return [
    ...FLOCI_DIST_CHECKS,
    ['VITE_COGNITO_USER_POOL_ID', cognitoUserPoolId],
    ['VITE_COGNITO_USER_POOL_CLIENT_ID', cognitoClientId],
  ];
}

function runSeeder(mode, stateDir) {
  const result = spawnSync(
    'uv',
    ['run', 'python', SEED_SCRIPT, '--mode', mode, '--state-dir', stateDir],
    { cwd: REPO_ROOT, encoding: 'utf8' },
  );
  if (result.status !== 0) {
    throw new Error(`Seeder failed for mode "${mode}": ${result.stderr || result.stdout}`);
  }
}

async function runCompare({ baseUrl, endpointUrl, stateDir, bucketOutDir, args, states, routes }) {
  const cli = [
    COMPARE_SCRIPT,
    '--url',
    baseUrl,
    '--storage-state-user',
    path.join(stateDir, 'user.json'),
    '--storage-state-admin',
    path.join(stateDir, 'admin.json'),
    '--allow-origin',
    endpointUrl,
    '--state',
    states.join(','),
  ];
  if (args.smoke) cli.push('--smoke');
  if (args.viewport) cli.push('--viewport', args.viewport);
  if (routes && routes.length > 0) cli.push('--route', routes.join(','));
  if (bucketOutDir) cli.push('--out', bucketOutDir);

  const { stdout, stderr } = await new Promise((resolve, reject) => {
    const child = spawn(process.execPath, cli, { cwd: REPO_ROOT, stdio: ['ignore', 'pipe', 'pipe'] });
    const outChunks = [];
    const errChunks = [];
    child.stdout.on('data', (chunk) => outChunks.push(chunk));
    child.stderr.on('data', (chunk) => errChunks.push(chunk));
    child.once('error', reject);
    child.once('close', () => {
      resolve({
        stdout: Buffer.concat(outChunks).toString('utf8'),
        stderr: Buffer.concat(errChunks).toString('utf8'),
      });
    });
  });
  if (!stdout || !stdout.trim()) {
    throw new Error(`compare_visual_parity.mjs produced no JSON output: ${stderr}`);
  }
  return JSON.parse(stdout);
}

export function planBuckets(args) {
  const routeFilter = splitFilter(args.route);
  const stateFilter = splitFilter(args.state);

  let routes = args.smoke
    ? ROUTE_CATALOG.filter((r) => !r.dialog && SMOKE_ROUTE_PATHS.includes(r.path))
    : ROUTE_CATALOG;
  if (routeFilter) {
    routes = routes.filter((r) => routeFilter.has(r.slug) || routeFilter.has(r.path));
  }

  const buckets = [];
  const requestedPopStates = args.smoke
    ? ['populated'].filter((s) => !stateFilter || stateFilter.has(s))
    : POPULATED_STATES.filter((s) => !stateFilter || stateFilter.has(s));

  if (requestedPopStates.length > 0) {
    const popRoutes = routes.filter((r) => r.states.some((s) => requestedPopStates.includes(s)));
    const isolatedPopBuckets = [
      { slugs: ['admin-user-data'], mode: 'populated-admin-user-data' },
      { slugs: ['dialog-admin-purge'], mode: 'populated-admin-purge' },
      { slugs: ['public-order', 'public-receipt'], mode: 'populated-public-receipt' },
    ];
    const isolatedSlugs = new Set(isolatedPopBuckets.flatMap((b) => b.slugs));
    const mainPopSlugs = popRoutes.filter((r) => !isolatedSlugs.has(r.slug)).map((r) => r.slug);
    const hasIsolated = popRoutes.some((r) => isolatedSlugs.has(r.slug));
    if (mainPopSlugs.length > 0) {
      buckets.push({
        mode: 'populated',
        states: requestedPopStates,
        routes: args.route || hasIsolated ? mainPopSlugs : null,
      });
    }
    for (const isolated of isolatedPopBuckets) {
      const matchedRoutes = popRoutes.filter((r) => isolated.slugs.includes(r.slug));
      if (matchedRoutes.length === 0) continue;
      const isolatedStates = requestedPopStates.filter((s) =>
        matchedRoutes.some((r) => r.states.includes(s)),
      );
      if (isolatedStates.length > 0) {
        buckets.push({
          mode: isolated.mode,
          states: isolatedStates,
          routes: matchedRoutes.map((r) => r.slug),
        });
      }
    }
  }

  const includeEmpty = !args.smoke && (!stateFilter || stateFilter.has('empty'));
  if (includeEmpty) {
    const grouped = new Map();
    for (const route of routes) {
      if (!route.states.includes('empty')) continue;
      const mode = EMPTY_MODE_BY_SLUG[route.slug] || 'empty-leaf';
      if (!grouped.has(mode)) grouped.set(mode, []);
      grouped.get(mode).push(route.slug);
    }
    for (const mode of ['empty-leaf', 'empty-campaigns', 'empty-root']) {
      const slugs = grouped.get(mode);
      if (slugs && slugs.length > 0) {
        buckets.push({ mode, states: ['empty'], routes: slugs });
      }
    }
  }
  return buckets;
}

async function main() {
  const args = parseCliArgs(process.argv.slice(2));
  const port = Number(args.port);
  if (!Number.isInteger(port) || port < 1 || port > 65535) {
    throw new Error(`Invalid --port value: ${args.port}`);
  }
  const distDir = path.resolve(REPO_ROOT, args.dist);
  const flociConfig = resolveFlociStackConfig();
  await verifyDistBuildConfig(distDir, { expected: buildFlociDistChecks(flociConfig) });
  const endpointUrl = process.env.FLOCI_ENDPOINT_URL || DEFAULT_ENDPOINT;
  const apiId = flociConfig.apiId;
  const baseUrl = `http://localhost:${port}`;
  const stateDir = await fs.mkdtemp(path.join(os.tmpdir(), 'kw-visual-state-'));
  const outDir = args.out ? path.resolve(args.out) : null;
  if (outDir) await fs.mkdir(outDir, { recursive: true });

  const server = createFlociServer({
    apiId,
    host: '127.0.0.1',
    port,
    staticDir: distDir,
    endpointUrl,
  });

  let tolerancePx = 0.5;
  const allResults = [];
  let failed = 0;

  try {
    await new Promise((resolve, reject) => {
      server.once('error', reject);
      server.listen(port, '127.0.0.1', resolve);
    });

    const buckets = planBuckets(args);
    if (buckets.length === 0) {
      throw new Error('No visual parity buckets matched --route/--state filters.');
    }
    for (const bucket of buckets) {
      runSeeder(bucket.mode, stateDir);
      const bucketOutDir = outDir ? path.join(outDir, bucket.mode) : null;
      const report = await runCompare({
        baseUrl,
        endpointUrl,
        stateDir,
        bucketOutDir,
        args,
        states: bucket.states,
        routes: bucket.routes,
      });
      if (typeof report.tolerancePx === 'number') tolerancePx = report.tolerancePx;
      if (Array.isArray(report.results)) allResults.push(...report.results);
      failed += Number(report.failed || 0);
    }
  } finally {
    await new Promise((resolve) => server.close(resolve));
    try {
      runSeeder('cleanup', stateDir);
    } catch (cleanupErr) {
      console.error(cleanupErr instanceof Error ? cleanupErr.message : String(cleanupErr));
    }
    await fs.rm(stateDir, { recursive: true, force: true });
  }

  const summary = {
    checked: allResults.length,
    passed: allResults.length - failed,
    failed,
    tolerancePx,
    results: allResults,
  };
  const jsonText = `${JSON.stringify(summary, null, 2)}\n`;
  if (outDir) {
    await fs.writeFile(path.join(outDir, 'summary.json'), jsonText, 'utf8');
  }
  process.stdout.write(jsonText);
  process.exitCode = failed === 0 ? 0 : 1;
}

const isMain = process.argv[1] && path.resolve(process.argv[1]) === import.meta.filename;
if (isMain) {
  await main();
}
