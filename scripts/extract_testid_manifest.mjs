import { mkdir, readdir, readFile, writeFile } from 'node:fs/promises';
import { dirname, join, relative, resolve } from 'node:path';

const repoRoot = resolve(import.meta.dirname, '..');
const frontendSrcDir = join(repoRoot, 'frontend', 'src');
const e2eDir = join(repoRoot, 'tests', 'e2e');
const testIdOutputPath = join(repoRoot, 'tests', 'visual', 'testid_manifest.json');
const e2eOutputPath = join(repoRoot, 'tests', 'visual', 'e2e_migration_manifest.json');

const STATIC_TESTID_RE =
  /\bdata-testid\s*=\s*(?:"([^"]+)"|'([^']+)'|\{\s*"([^"]+)"\s*\}|\{\s*'([^']+)'\s*\})/g;
const DYNAMIC_TESTID_RE = /\bdata-testid\s*=\s*\{\s*`([^`]+)`\s*\}/g;
const MUI_SELECTOR_RE = /\.Mui[A-Za-z0-9_-]*/g;
const GRAPHQL_REF_RE = /\/graphql\b/;

function sortStrings(values) {
  return [...values].sort((a, b) => a.localeCompare(b, 'en'));
}

function toPosixRelative(filePath) {
  return relative(repoRoot, filePath).split('\\').join('/');
}

async function collectFiles(dir, predicate) {
  const entries = await readdir(dir, { withFileTypes: true });
  const files = [];
  for (const entry of entries) {
    const fullPath = join(dir, entry.name);
    if (entry.isDirectory()) {
      files.push(...(await collectFiles(fullPath, predicate)));
    } else if (entry.isFile() && predicate(entry.name)) {
      files.push(fullPath);
    }
  }
  return files;
}

function addOccurrence(map, id, relFile) {
  let files = map.get(id);
  if (!files) {
    files = new Set();
    map.set(id, files);
  }
  files.add(relFile);
}

function toManifestEntries(map) {
  return sortStrings(map.keys()).map((id) => ({
    id,
    files: sortStrings(map.get(id)),
  }));
}

async function buildTestIdManifest() {
  const files = (
    await collectFiles(
      frontendSrcDir,
      (name) => (name.endsWith('.ts') || name.endsWith('.tsx')) && !name.includes('.test.'),
    )
  ).sort();

  const staticIds = new Map();
  const dynamicIds = new Map();
  for (const file of files) {
    const relFile = toPosixRelative(file);
    const content = await readFile(file, 'utf8');
    for (const match of content.matchAll(STATIC_TESTID_RE)) {
      const id = match[1] ?? match[2] ?? match[3] ?? match[4];
      addOccurrence(staticIds, id, relFile);
    }
    for (const match of content.matchAll(DYNAMIC_TESTID_RE)) {
      addOccurrence(dynamicIds, match[1], relFile);
    }
  }

  const testIds = toManifestEntries(staticIds);
  const dynamicTestIds = toManifestEntries(dynamicIds);
  return {
    count: testIds.length,
    dynamicCount: dynamicTestIds.length,
    testIds,
    dynamicTestIds,
  };
}

async function buildE2eMigrationManifest() {
  const files = (await collectFiles(e2eDir, (name) => name.endsWith('.py'))).sort();
  const muiFiles = [];
  const uniqueMui = new Set();
  let muiTotalCount = 0;

  const graphqlFiles = [];
  let graphqlTotalCount = 0;

  for (const file of files) {
    const relFile = toPosixRelative(file);
    const lines = (await readFile(file, 'utf8')).split(/\r?\n/);
    const muiEntries = [];
    const graphqlEntries = [];

    for (let index = 0; index < lines.length; index += 1) {
      const lineNumber = index + 1;
      const line = lines[index];
      const text = line.trim();

      for (const match of line.matchAll(MUI_SELECTOR_RE)) {
        const selector = match[0];
        uniqueMui.add(selector);
        muiEntries.push({ line: lineNumber, selector, text });
      }
      if (GRAPHQL_REF_RE.test(line)) {
        graphqlEntries.push({ line: lineNumber, text });
      }
    }

    if (muiEntries.length > 0) {
      muiTotalCount += muiEntries.length;
      muiFiles.push({ file: relFile, count: muiEntries.length, entries: muiEntries });
    }
    if (graphqlEntries.length > 0) {
      graphqlTotalCount += graphqlEntries.length;
      graphqlFiles.push({ file: relFile, count: graphqlEntries.length, entries: graphqlEntries });
    }
  }

  return {
    muiSelectors: {
      count: muiTotalCount,
      uniqueCount: uniqueMui.size,
      unique: sortStrings(uniqueMui),
      files: muiFiles,
    },
    graphqlCalls: {
      count: graphqlTotalCount,
      files: graphqlFiles,
    },
  };
}

async function writeJson(outputPath, data) {
  await mkdir(dirname(outputPath), { recursive: true });
  await writeFile(outputPath, `${JSON.stringify(data, null, 2)}\n`, 'utf8');
}

async function main() {
  const testIdManifest = await buildTestIdManifest();
  const e2eManifest = await buildE2eMigrationManifest();

  await writeJson(testIdOutputPath, testIdManifest);
  await writeJson(e2eOutputPath, e2eManifest);

  console.log(
    `Wrote ${testIdManifest.count} static (+${testIdManifest.dynamicCount} dynamic) data-testid entries to ${toPosixRelative(testIdOutputPath)}`,
  );
  console.log(
    `Wrote ${e2eManifest.muiSelectors.count} .Mui* selector matches and ${e2eManifest.graphqlCalls.count} /graphql matches to ${toPosixRelative(e2eOutputPath)}`,
  );
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
