import fs from 'node:fs/promises';
import path from 'node:path';
import { parseArgs } from 'node:util';

const ORACLE_STYLE_PROPS = [
  'fontSize',
  'fontWeight',
  'lineHeight',
  'paddingTop',
  'paddingRight',
  'paddingBottom',
  'paddingLeft',
  'gap',
  'borderRadius',
  'boxShadow',
  'color',
  'backgroundColor',
];

const ORACLE_SELECTORS = [
  'header',
  'nav',
  'main',
  'footer',
  'h1',
  'h2',
  'h3',
  'h4',
  'h5',
  'h6',
  '.MuiCard-root',
  '.kw-card',
  'a[href]',
  'button',
  '[role="button"]',
  '[role="tab"]',
  '[data-testid]',
  'input:not([type="hidden"])',
  'select',
  'textarea',
  '[role="combobox"]',
  '[role="progressbar"]',
  'th',
  'td',
  '[role="alert"]',
  '[role="dialog"]',
  'dialog[open]',
].join(',');

const CONTAINER_ROLES = new Set([
  'main',
  'banner',
  'navigation',
  'contentinfo',
  'region',
  'card',
  'article',
  'dialog',
]);
const CONTAINER_TAGS = new Set(['main', 'header', 'nav', 'footer', 'section', 'article']);
const RECT_AXES = ['x', 'y', 'width', 'height'];
const ZERO_WIDTH_RE = /[\u200B-\u200D\uFEFF]/g;
const LOOPBACK_ORIGIN_RE = /https?:\/\/(?:127\.0\.0\.1|localhost):\d+(?=\/|$)/g;

export function sanitizeOracleText(raw) {
  return String(raw || '')
    .replace(ZERO_WIDTH_RE, '')
    .replace(LOOPBACK_ORIGIN_RE, 'http://127.0.0.1:0')
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, 64);
}

export function resolveSemanticRole({ tag, explicitRole, inputType, hasHref, isCard }) {
  if (explicitRole) return explicitRole;
  const tagRoles = {
    header: 'banner',
    nav: 'navigation',
    main: 'main',
    footer: 'contentinfo',
    button: 'button',
    select: 'combobox',
    textarea: 'textbox',
    th: 'columnheader',
    td: 'cell',
    dialog: 'dialog',
  };
  if (tagRoles[tag]) return tagRoles[tag];
  if (tag === 'a' && hasHref) return 'link';
  if (/^h[1-6]$/.test(tag)) return 'heading';
  if (tag === 'input') {
    const normalizedType = String(inputType || '').toLowerCase();
    if (normalizedType === 'checkbox') return 'checkbox';
    if (normalizedType === 'radio') return 'radio';
    return 'textbox';
  }
  if (isCard) return 'card';
  return tag;
}

export function buildOracleBaseKey({ testId, role, label, isContainer }) {
  if (testId) return `testid:${testId}`;
  if (isContainer) return `${role}|${label || 'container'}`;
  return `${role}|${label || '-'}`;
}

function parsePx(value) {
  if (typeof value !== 'string') return null;
  const match = /^(-?\d+(?:\.\d+)?)px$/.exec(value.trim());
  return match ? Number(match[1]) : null;
}

function isContainerEntry(entry) {
  return CONTAINER_ROLES.has(entry.role) || CONTAINER_TAGS.has(entry.tag);
}

function buildSelectorHint({ tag, testId, id }) {
  if (testId) return `[data-testid="${testId}"]`;
  // Exclude both React 18 (:r0:) and React 19 (_r_0_) auto-generated useId() attributes.
  if (id && !/^(:r|_r)/.test(id)) return `${tag}#${id}`;
  return tag;
}

function buildElementLabel(raw, isContainer) {
  const ariaLabel = sanitizeOracleText(raw.ariaLabel);
  if (isContainer) return ariaLabel;
  if (raw.tag === 'select') {
    return sanitizeOracleText(raw.selectedOptionText) || ariaLabel;
  }
  return sanitizeOracleText(raw.ariaLabel || raw.placeholder || raw.textContent || '');
}

export async function extractDomOracle(page) {
  const snapshot = await page.evaluate(
    ({ selectors, styleProps, containerRoles, containerTags }) => {
      const containerRoleSet = new Set(containerRoles);
      const containerTagSet = new Set(containerTags);
      const round2 = (n) => Math.round(n * 100) / 100;
      const isVisible = (el) => {
        const style = window.getComputedStyle(el);
        if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') {
          return false;
        }
        const rect = el.getBoundingClientRect();
        return rect.width > 0 && rect.height > 0;
      };

      const seen = new Set();
      const rawElements = [];
      const nodes = Array.from(document.querySelectorAll(selectors));

      for (const el of nodes) {
        if (seen.has(el) || !isVisible(el)) continue;
        seen.add(el);

        const rect = el.getBoundingClientRect();
        const computed = window.getComputedStyle(el);
        const styles = {};
        for (const prop of styleProps) {
          styles[prop] = computed[prop];
        }

        const tag = el.tagName.toLowerCase();
        const explicitRole = el.getAttribute('role') || '';
        const isCard = el.classList.contains('MuiCard-root') || el.classList.contains('kw-card');
        const skipTextContent =
          tag === 'dialog' || isCard || containerTagSet.has(tag) || containerRoleSet.has(explicitRole);
        const selectedOption = tag === 'select' && el.selectedOptions ? el.selectedOptions[0] : null;

        rawElements.push({
          tag,
          explicitRole,
          inputType: tag === 'input' ? el.getAttribute('type') || '' : '',
          hasHref: tag === 'a' && el.hasAttribute('href'),
          isCard,
          testId: el.getAttribute('data-testid') || '',
          id: el.getAttribute('id') || '',
          ariaLabel: el.getAttribute('aria-label') || '',
          placeholder: el.getAttribute('placeholder') || '',
          selectedOptionText: selectedOption ? selectedOption.textContent || '' : '',
          textContent: skipTextContent ? '' : el.textContent || '',
          rect: {
            x: round2(rect.x),
            y: round2(rect.y),
            width: round2(rect.width),
            height: round2(rect.height),
          },
          styles,
        });
      }

      return {
        urlPath: window.location.pathname,
        viewport: {
          width: window.innerWidth,
          height: window.innerHeight,
        },
        rawElements,
      };
    },
    {
      selectors: ORACLE_SELECTORS,
      styleProps: ORACLE_STYLE_PROPS,
      containerRoles: Array.from(CONTAINER_ROLES),
      containerTags: Array.from(CONTAINER_TAGS),
    },
  );

  const keyCounts = new Map();
  const elements = {};
  for (const raw of snapshot.rawElements) {
    const role = resolveSemanticRole({
      tag: raw.tag,
      explicitRole: raw.explicitRole,
      inputType: raw.inputType,
      hasHref: raw.hasHref,
      isCard: raw.isCard,
    });
    const isContainer = isContainerEntry({ role, tag: raw.tag });
    const text = buildElementLabel(raw, isContainer);
    const baseKey = buildOracleBaseKey({
      testId: raw.testId,
      role,
      label: text,
      isContainer,
    });
    const index = keyCounts.get(baseKey) ?? 0;
    keyCounts.set(baseKey, index + 1);
    elements[`${baseKey}#${index}`] = {
      tag: raw.tag,
      role,
      testId: raw.testId || null,
      text,
      selectorHint: buildSelectorHint(raw),
      rect: raw.rect,
      styles: raw.styles,
    };
  }

  return {
    urlPath: snapshot.urlPath,
    viewport: snapshot.viewport,
    elementCount: Object.keys(elements).length,
    elements,
  };
}

function matchesIgnoreSelector(entry, sel) {
  const trimmed = sel.trim();
  if (!trimmed) return false;
  if (entry.selectorHint === trimmed) return true;
  if (trimmed.startsWith('[data-testid="') && trimmed.endsWith('"]')) {
    return entry.testId === trimmed.slice(14, -2);
  }
  if (trimmed.startsWith('text:')) {
    return Boolean(entry.text && !isContainerEntry(entry) && entry.text.includes(trimmed.slice(5)));
  }
  if (trimmed.startsWith('role=')) {
    const colonIdx = trimmed.indexOf(':');
    if (colonIdx > 5) {
      const targetRole = trimmed.slice(5, colonIdx);
      const targetText = trimmed.slice(colonIdx + 1);
      return entry.role === targetRole && entry.text === targetText;
    }
  }
  if (trimmed.startsWith('role:')) {
    return entry.role === trimmed.slice(5);
  }
  return entry.tag === trimmed.toLowerCase();
}

export function isIgnoredEntry(key, entry, ignoreSelectors, ignoreMatchers = []) {
  if (ignoreMatchers.some((matcher) => matcher(key, entry))) return true;
  return ignoreSelectors.some((sel) => matchesIgnoreSelector(entry, sel));
}

function shouldCompareTag(b, c) {
  if (b.role === 'heading' || c.role === 'heading') return true;
  if ((b.role === 'textbox' || c.role === 'textbox') && (b.tag === 'textarea' || c.tag === 'textarea')) return true;
  return false;
}

function compareSemanticProps(key, b, c, diffs) {
  for (const prop of ['role', 'text']) {
    if (b[prop] !== c[prop]) {
      diffs.push({ key, kind: 'semantic', property: prop, expected: b[prop], actual: c[prop] });
    }
  }
  if (shouldCompareTag(b, c) && b.tag !== c.tag) {
    diffs.push({ key, kind: 'semantic', property: 'tag', expected: b.tag, actual: c.tag });
  }
}

function compareRect(key, b, c, tolerancePx, diffs) {
  for (const axis of RECT_AXES) {
    const delta = Math.abs(b.rect[axis] - c.rect[axis]);
    if (delta > tolerancePx) {
      diffs.push({
        key,
        kind: 'rect',
        property: axis,
        expected: b.rect[axis],
        actual: c.rect[axis],
        delta: Math.round(delta * 100) / 100,
      });
    }
  }
}

function compareStyles(key, b, c, tolerancePx, diffs) {
  for (const prop of ORACLE_STYLE_PROPS) {
    const bv = b.styles[prop];
    const cv = c.styles[prop];
    if (bv === cv) continue;
    const bPx = parsePx(bv);
    const cPx = parsePx(cv);
    if (bPx !== null && cPx !== null && Math.abs(bPx - cPx) <= tolerancePx) continue;
    diffs.push({ key, kind: 'style', property: prop, expected: bv, actual: cv });
  }
}

function compareElement(key, b, c, tolerancePx, diffs) {
  if (!b) {
    diffs.push({ key, kind: 'added', expected: null, actual: c });
    return;
  }
  if (!c) {
    diffs.push({ key, kind: 'missing', expected: b, actual: null });
    return;
  }
  compareSemanticProps(key, b, c, diffs);
  compareRect(key, b, c, tolerancePx, diffs);
  compareStyles(key, b, c, tolerancePx, diffs);
}

export function compareDomOracles(
  baseline,
  candidate,
  { tolerancePx = 0.5, ignoreSelectors = [], ignoreMatchers = [] } = {},
) {
  const baseElements = baseline?.elements ?? {};
  const candidateElements = candidate?.elements ?? {};
  const diffs = [];
  const ignoredKeys = [];
  const allKeys = new Set([...Object.keys(baseElements), ...Object.keys(candidateElements)]);

  for (const key of allKeys) {
    const b = baseElements[key];
    const c = candidateElements[key];
    const isIgnored =
      (b && isIgnoredEntry(key, b, ignoreSelectors, ignoreMatchers)) ||
      (c && isIgnoredEntry(key, c, ignoreSelectors, ignoreMatchers));
    if (isIgnored) {
      ignoredKeys.push(key);
      continue;
    }
    compareElement(key, b, c, tolerancePx, diffs);
  }

  return {
    match: diffs.length === 0,
    tolerancePx,
    baselineCount: Object.keys(baseElements).length,
    candidateCount: Object.keys(candidateElements).length,
    ignoredCount: ignoredKeys.length,
    diffCount: diffs.length,
    diffs,
  };
}

async function runCli() {
  let parsed;
  try {
    parsed = parseArgs({
      args: process.argv.slice(2),
      strict: true,
      allowPositionals: true,
      options: {
        tolerance: { type: 'string' },
        ignore: { type: 'string' },
      },
    });
  } catch (err) {
    console.error(err.message);
    process.exitCode = 2;
    return;
  }
  const [command, first, second] = parsed.positionals;
  if (command !== 'compare' || !first || !second) {
    console.error(
      'Usage: node scripts/extract_dom_oracle.mjs compare <baseline.json> <candidate.json> [--tolerance 0.5] [--ignore sel1,sel2]',
    );
    process.exitCode = 2;
    return;
  }
  const [baseRaw, candidateRaw] = await Promise.all([
    fs.readFile(path.resolve(first), 'utf8'),
    fs.readFile(path.resolve(second), 'utf8'),
  ]);
  const tolerancePx = parsed.values.tolerance !== undefined ? Number(parsed.values.tolerance) : 0.5;
  if (!Number.isFinite(tolerancePx) || tolerancePx < 0) {
    console.error(`Invalid --tolerance value "${parsed.values.tolerance}": expected a finite non-negative number.`);
    process.exitCode = 2;
    return;
  }
  const ignoreSelectors = parsed.values.ignore ? parsed.values.ignore.split(',') : [];
  const result = compareDomOracles(JSON.parse(baseRaw), JSON.parse(candidateRaw), {
    tolerancePx,
    ignoreSelectors,
  });
  console.log(JSON.stringify(result, null, 2));
  process.exitCode = result.match ? 0 : 1;
}

const isMain = process.argv[1] && path.resolve(process.argv[1]) === import.meta.filename;
if (isMain) {
  await runCli();
}
