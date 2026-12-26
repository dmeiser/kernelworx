import { mkdir, readdir, readFile, writeFile } from 'node:fs/promises';
import { dirname, join, relative, resolve } from 'node:path';

const repoRoot = resolve(import.meta.dirname, '..');
const frontendSrcDir = join(repoRoot, 'frontend', 'src');
const e2eDir = join(repoRoot, 'tests', 'e2e');
const testIdOutputPath = join(repoRoot, 'tests', 'visual', 'testid_manifest.json');
const e2eOutputPath = join(repoRoot, 'tests', 'visual', 'e2e_migration_manifest.json');

const STATIC_TESTID_RE =
  /(?:\bdata-testid\s*=\s*(?:"([^"]+)"|'([^']+)'|`([^`$]+)`|\{\s*"([^"]+)"\s*\}|\{\s*'([^']+)'\s*\}|\{\s*`([^`$]+)`\s*\})|['"]data-testid['"]\s*:\s*(?:"([^"]+)"|'([^']+)'|`([^`$]+)`))/g;
const DYNAMIC_TESTID_RE =
  /(?:\bdata-testid\s*=\s*\{\s*`([^`]*\$\{[^`]+)`\s*\}|['"]data-testid['"]\s*:\s*`([^`]*\$\{[^`]+)`)/g;
const MUI_SELECTOR_RE = /(?:\.Mui[A-Za-z0-9_-]*|Mui[A-Z][A-Za-z0-9_-]*)/g;
const GRAPHQL_REF_RE = /\/graphql\b/;
const ACCESSIBLE_LOCATOR_RE = /\b(get_by_role|get_by_label|get_by_text)\s*\(/g;

function sortStrings(values) {
  return [...values].sort((a, b) => a.localeCompare(b, 'en'));
}

function toPosixRelative(filePath) {
  return relative(repoRoot, filePath).split('\\').join('/');
}

function stripJsComments(source) {
  return source
    .replace(/\{\/\*[\s\S]*?\*\/\}/g, (m) => m.replace(/[^\n]/g, ' '))
    .replace(/\/\*[\s\S]*?\*\//g, (m) => m.replace(/[^\n]/g, ' '))
    .replace(/(^|[^:\\])\/\/[^\n]*/gm, '$1');
}

function stripPythonCommentsAndDocstrings(lines) {
  const result = [];
  let tripleQuote = null;
  let tripleIsDocstring = false;
  for (const raw of lines) {
    let out = '';
    let i = 0;
    let inQuote = null;
    while (i < raw.length) {
      if (tripleQuote) {
        const end = raw.indexOf(tripleQuote, i);
        if (end === -1) {
          if (!tripleIsDocstring) out += raw.slice(i);
          break;
        }
        if (!tripleIsDocstring) out += raw.slice(i, end + 3);
        i = end + 3;
        tripleQuote = null;
        tripleIsDocstring = false;
        continue;
      }
      if (inQuote) {
        out += raw[i];
        if (raw[i] === '\\' && i + 1 < raw.length) {
          out += raw[i + 1];
          i += 2;
          continue;
        }
        if (raw[i] === inQuote) inQuote = null;
        i += 1;
        continue;
      }
      const ch = raw[i];
      if (ch === '#') break;
      const tri = raw.slice(i, i + 3);
      if (tri === '"""' || tri === "'''") {
        // Strip leading statement docstrings (including r/u/f-prefixed forms) while keeping inline triple-quoted values intact.
        const isDoc = /^[rRuUfFbB]{0,2}$/.test(out.trim());
        tripleQuote = tri;
        tripleIsDocstring = isDoc;
        if (isDoc) {
          out = '';
        } else {
          out += tri;
        }
        i += 3;
        continue;
      }
      if (ch === '"' || ch === "'") {
        inQuote = ch;
      }
      out += ch;
      i += 1;
    }
    result.push(out);
  }
  return result;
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
  let entry = map.get(id);
  if (!entry) {
    entry = { occurrenceCount: 0, files: new Set() };
    map.set(id, entry);
  }
  entry.occurrenceCount += 1;
  entry.files.add(relFile);
}

function toManifestEntries(map) {
  return sortStrings(map.keys()).map((id) => {
    const entry = map.get(id);
    return {
      id,
      occurrenceCount: entry.occurrenceCount,
      files: sortStrings(entry.files),
    };
  });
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
  let totalOccurrences = 0;
  let totalDynamicOccurrences = 0;

  for (const file of files) {
    const relFile = toPosixRelative(file);
    const cleaned = stripJsComments(await readFile(file, 'utf8'));
    for (const match of cleaned.matchAll(STATIC_TESTID_RE)) {
      const id = match.slice(1).find((value) => value !== undefined);
      if (id !== undefined) {
        addOccurrence(staticIds, id, relFile);
        totalOccurrences += 1;
      }
    }
    for (const match of cleaned.matchAll(DYNAMIC_TESTID_RE)) {
      const id = match[1] ?? match[2];
      if (id !== undefined) {
        addOccurrence(dynamicIds, id, relFile);
        totalDynamicOccurrences += 1;
      }
    }
  }

  const testIds = toManifestEntries(staticIds);
  const dynamicTestIds = toManifestEntries(dynamicIds);
  return {
    count: testIds.length,
    totalOccurrences,
    dynamicCount: dynamicTestIds.length,
    totalDynamicOccurrences,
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

  const accessibleCounts = { get_by_role: 0, get_by_label: 0, get_by_text: 0 };
  const accessibleFiles = [];
  let accessibleTotalCount = 0;

  for (const file of files) {
    const relFile = toPosixRelative(file);
    const rawLines = (await readFile(file, 'utf8')).split(/\r?\n/);
    const codeLines = stripPythonCommentsAndDocstrings(rawLines);
    const muiEntries = [];
    const graphqlEntries = [];
    let fileAccessibleCount = 0;

    for (let index = 0; index < codeLines.length; index += 1) {
      const lineNumber = index + 1;
      const line = codeLines[index];
      const text = rawLines[index].trim();

      for (const match of line.matchAll(MUI_SELECTOR_RE)) {
        const selector = match[0];
        uniqueMui.add(selector);
        muiEntries.push({ line: lineNumber, selector, text });
      }
      if (GRAPHQL_REF_RE.test(line)) {
        graphqlEntries.push({ line: lineNumber, text });
      }
      for (const match of line.matchAll(ACCESSIBLE_LOCATOR_RE)) {
        accessibleCounts[match[1]] += 1;
        fileAccessibleCount += 1;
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
    if (fileAccessibleCount > 0) {
      accessibleTotalCount += fileAccessibleCount;
      accessibleFiles.push({ file: relFile, count: fileAccessibleCount });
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
    accessibleLocators: {
      count: accessibleTotalCount,
      byMethod: accessibleCounts,
      files: accessibleFiles,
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
    `Wrote ${testIdManifest.count} static (${testIdManifest.totalOccurrences} occurrences, +${testIdManifest.dynamicCount} dynamic) data-testid entries to ${toPosixRelative(testIdOutputPath)}`,
  );
  console.log(
    `Wrote ${e2eManifest.muiSelectors.count} .Mui*/Mui* selector matches, ${e2eManifest.graphqlCalls.count} /graphql code matches, and ${e2eManifest.accessibleLocators.count} accessible locators to ${toPosixRelative(e2eOutputPath)}`,
  );
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
