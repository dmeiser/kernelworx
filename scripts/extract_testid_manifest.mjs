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
const PY_DEF_LINE_RE = /^\s*def\s+/;
const GRAPHQL_REF_RE =
  /\/graphql(?=["'/?#])|\b(?:_graphql_with_api_key|_await_mutation|_graphql_response_for)\s*\(|os\.environ(?:\.get)?\s*[\[(]\s*["']TEST_APPSYNC_(?:ENDPOINT|API_KEY)["']|os\.getenv\s*\(\s*["']TEST_APPSYNC_(?:ENDPOINT|API_KEY)["']/;
const ACCESSIBLE_LOCATOR_RE =
  /\b(get_by_role|get_by_label|get_by_text|get_by_alt_text|get_by_placeholder|get_by_test_id)\s*\(/g;
const HELPER_WRAPPER_RE = /\b(get_by_role_button)\s*\(/g;
const DOCSTRING_PREFIX_RE = /^[rRuUfFbB]{0,2}$/;

const ACCESSIBLE_METHODS = [
  'get_by_role',
  'get_by_label',
  'get_by_text',
  'get_by_alt_text',
  'get_by_placeholder',
  'get_by_test_id',
];

const HELPER_WRAPPER_METHODS = ['get_by_role_button'];

function compareCodePoints(a, b) {
  if (a < b) {
    return -1;
  }
  return a > b ? 1 : 0;
}

function sortStrings(values) {
  return [...values].sort(compareCodePoints);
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

function consumeTripleQuoteBody(raw, startIndex, state) {
  const end = raw.indexOf(state.tripleQuote, startIndex);
  if (end === -1) {
    return { text: state.tripleIsDocstring ? '' : raw.slice(startIndex), nextIndex: raw.length };
  }
  const text = state.tripleIsDocstring ? '' : raw.slice(startIndex, end + 3);
  state.tripleQuote = null;
  state.tripleIsDocstring = false;
  return { text, nextIndex: end + 3 };
}

function consumeQuotedChar(raw, index, state) {
  const ch = raw[index];
  if (ch === '\\' && index + 1 < raw.length) {
    return { text: raw.slice(index, index + 2), nextIndex: index + 2 };
  }
  if (ch === state.inQuote) {
    state.inQuote = null;
  }
  return { text: ch, nextIndex: index + 1 };
}

function startTripleQuote(tri, out, state) {
  // Triple-quoted strings inside parens/brackets/braces are value expressions, never docstrings.
  const isDoc = state.parenDepth === 0 && DOCSTRING_PREFIX_RE.test(out.trim());
  state.tripleQuote = tri;
  state.tripleIsDocstring = isDoc;
  return isDoc ? '' : out + tri;
}

function updateParenDepth(ch, state) {
  if (ch === '(' || ch === '[' || ch === '{') {
    state.parenDepth += 1;
  } else if (ch === ')' || ch === ']' || ch === '}') {
    state.parenDepth = Math.max(0, state.parenDepth - 1);
  }
}

function stripPythonLine(raw, state) {
  let out = '';
  let i = 0;
  while (i < raw.length) {
    if (state.tripleQuote) {
      const step = consumeTripleQuoteBody(raw, i, state);
      out += step.text;
      i = step.nextIndex;
      continue;
    }
    if (state.inQuote) {
      const step = consumeQuotedChar(raw, i, state);
      out += step.text;
      i = step.nextIndex;
      continue;
    }
    const ch = raw[i];
    if (ch === '#') {
      break;
    }
    const tri = raw.slice(i, i + 3);
    if (tri === '"""' || tri === "'''") {
      out = startTripleQuote(tri, out, state);
      i += 3;
      continue;
    }
    if (ch === '"' || ch === "'") {
      state.inQuote = ch;
    } else {
      updateParenDepth(ch, state);
    }
    out += ch;
    i += 1;
  }
  return out;
}

export function stripPythonCommentsAndDocstrings(lines) {
  const state = { tripleQuote: null, tripleIsDocstring: false, inQuote: null, parenDepth: 0 };
  return lines.map((raw) => {
    state.inQuote = null;
    return stripPythonLine(raw, state);
  });
}

async function collectFiles(dir, predicate) {
  const entries = await readdir(dir, { recursive: true, withFileTypes: true });
  return entries
    .filter((entry) => entry.isFile() && predicate(entry.name))
    .map((entry) => join(entry.parentPath, entry.name))
    .sort(compareCodePoints);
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

function extractTestIdsFromSource(cleaned, relFile, staticIds, dynamicIds) {
  let staticCount = 0;
  let dynamicCount = 0;
  for (const match of cleaned.matchAll(STATIC_TESTID_RE)) {
    const id = match.slice(1).find((value) => value !== undefined);
    if (id !== undefined) {
      addOccurrence(staticIds, id, relFile);
      staticCount += 1;
    }
  }
  for (const match of cleaned.matchAll(DYNAMIC_TESTID_RE)) {
    const id = match[1] ?? match[2];
    if (id !== undefined) {
      addOccurrence(dynamicIds, id, relFile);
      dynamicCount += 1;
    }
  }
  return { staticCount, dynamicCount };
}

async function buildTestIdManifest() {
  const files = await collectFiles(
    frontendSrcDir,
    (name) => (name.endsWith('.ts') || name.endsWith('.tsx')) && !name.includes('.test.'),
  );
  const staticIds = new Map();
  const dynamicIds = new Map();
  let totalOccurrences = 0;
  let totalDynamicOccurrences = 0;

  for (const file of files) {
    const cleaned = stripJsComments(await readFile(file, 'utf8'));
    const counts = extractTestIdsFromSource(cleaned, toPosixRelative(file), staticIds, dynamicIds);
    totalOccurrences += counts.staticCount;
    totalDynamicOccurrences += counts.dynamicCount;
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

function createEmptyAccessibleCounts() {
  return Object.fromEntries(ACCESSIBLE_METHODS.map((method) => [method, 0]));
}

function createEmptyHelperWrapperCounts() {
  return Object.fromEntries(HELPER_WRAPPER_METHODS.map((method) => [method, 0]));
}

function scanE2eFileLines(rawLines, codeLines, uniqueMui, accessibleCounts, helperWrapperCounts) {
  const muiEntries = [];
  const graphqlEntries = [];
  let fileAccessibleCount = 0;

  for (let index = 0; index < codeLines.length; index += 1) {
    const lineNumber = index + 1;
    const line = codeLines[index];
    const text = rawLines[index].trim();
    const isDefLine = PY_DEF_LINE_RE.test(line);

    for (const match of line.matchAll(MUI_SELECTOR_RE)) {
      uniqueMui.add(match[0]);
      muiEntries.push({ line: lineNumber, selector: match[0], text });
    }
    if (!isDefLine && GRAPHQL_REF_RE.test(line)) {
      graphqlEntries.push({ line: lineNumber, text });
    }
    if (!isDefLine) {
      for (const match of line.matchAll(ACCESSIBLE_LOCATOR_RE)) {
        accessibleCounts[match[1]] += 1;
        fileAccessibleCount += 1;
      }
      for (const match of line.matchAll(HELPER_WRAPPER_RE)) {
        helperWrapperCounts[match[1]] += 1;
      }
    }
  }
  return { muiEntries, graphqlEntries, fileAccessibleCount };
}

async function buildE2eMigrationManifest() {
  const files = await collectFiles(e2eDir, (name) => name.endsWith('.py'));
  const muiFiles = [];
  const uniqueMui = new Set();
  const graphqlFiles = [];
  const accessibleCounts = createEmptyAccessibleCounts();
  const helperWrapperCounts = createEmptyHelperWrapperCounts();
  const accessibleFiles = [];
  let muiTotalCount = 0;
  let graphqlTotalCount = 0;
  let accessibleTotalCount = 0;

  for (const file of files) {
    const relFile = toPosixRelative(file);
    const rawLines = (await readFile(file, 'utf8')).split(/\r?\n/);
    const codeLines = stripPythonCommentsAndDocstrings(rawLines);
    const { muiEntries, graphqlEntries, fileAccessibleCount } = scanE2eFileLines(
      rawLines,
      codeLines,
      uniqueMui,
      accessibleCounts,
      helperWrapperCounts,
    );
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
    muiSelectors: { count: muiTotalCount, uniqueCount: uniqueMui.size, unique: sortStrings(uniqueMui), files: muiFiles },
    graphqlCalls: { count: graphqlTotalCount, files: graphqlFiles },
    accessibleLocators: {
      count: accessibleTotalCount,
      byMethod: accessibleCounts,
      helperWrappers: helperWrapperCounts,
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
    `Wrote ${e2eManifest.muiSelectors.count} .Mui*/Mui* selector matches, ${e2eManifest.graphqlCalls.count} GraphQL code matches, and ${e2eManifest.accessibleLocators.count} accessible locators to ${toPosixRelative(e2eOutputPath)}`,
  );
}

const isMain = process.argv[1] !== undefined && resolve(process.argv[1]) === import.meta.filename;
if (isMain) {
  main().catch((err) => {
    console.error(err);
    process.exit(1);
  });
}
