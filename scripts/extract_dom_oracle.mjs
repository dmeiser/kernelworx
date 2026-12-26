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
    if (inputType === 'checkbox') return 'checkbox';
    if (inputType === 'radio') return 'radio';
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

export async function extractDomOracle(page) {
  return page.evaluate(
    ({ selectors, styleProps, containerRoles, containerTags }) => {
      const containerRoleSet = new Set(containerRoles);
      const containerTagSet = new Set(containerTags);
      const round2 = (n) => Math.round(n * 100) / 100;
      const sanitize = (raw) =>
        String(raw || '')
          .replace(/[\u200B-\u200D\uFEFF]/g, '')
          .replace(/https?:\/\/(?:127\.0\.0\.1|localhost):\d+(?=\/|$)/g, 'http://127.0.0.1:0')
          .replace(/\s+/g, ' ')
          .trim()
          .slice(0, 64);
      const isVisible = (el) => {
        const style = window.getComputedStyle(el);
        if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') {
          return false;
        }
        const rect = el.getBoundingClientRect();
        return rect.width > 0 && rect.height > 0;
      };
      const tagRoleMap = {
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
      const semanticRole = (el) => {
        const explicit = el.getAttribute('role');
        if (explicit) return explicit;
        const tag = el.tagName.toLowerCase();
        if (tagRoleMap[tag]) return tagRoleMap[tag];
        if (tag === 'a' && el.hasAttribute('href')) return 'link';
        if (/^h[1-6]$/.test(tag)) return 'heading';
        if (tag === 'input') {
          const inputType = (el.getAttribute('type') || '').toLowerCase();
          if (inputType === 'checkbox') return 'checkbox';
          if (inputType === 'radio') return 'radio';
          return 'textbox';
        }
        if (el.classList.contains('MuiCard-root') || el.classList.contains('kw-card')) return 'card';
        return tag;
      };
      const elementLabel = (el, tag, isContainer) => {
        const ariaLabel = sanitize(el.getAttribute('aria-label'));
        if (isContainer) return ariaLabel;
        if (tag === 'select') {
          const selected = el.selectedOptions && el.selectedOptions[0];
          return sanitize(selected ? selected.textContent : '') || ariaLabel;
        }
        return sanitize(el.getAttribute('aria-label') || el.getAttribute('placeholder') || el.textContent || '');
      };
      const cssSelectorHint = (el) => {
        const tag = el.tagName.toLowerCase();
        const testId = el.getAttribute('data-testid');
        if (testId) return `[data-testid="${testId}"]`;
        const id = el.getAttribute('id');
        // Exclude both React 18 (:r0:) and React 19 (_r_0_) auto-generated useId() attributes.
        if (id && !/^(:r|_r)/.test(id)) return `${tag}#${id}`;
        return tag;
      };

      const seen = new Set();
      const keyCounts = new Map();
      const elements = {};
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
        const role = semanticRole(el);
        const isContainer = containerRoleSet.has(role) || containerTagSet.has(tag);
        const testId = el.getAttribute('data-testid') || '';
        const text = elementLabel(el, tag, isContainer);
        const baseKey = testId
          ? `testid:${testId}`
          : isContainer
            ? `${role}|${text || 'container'}`
            : `${role}|${text || '-'}`;
        const index = keyCounts.get(baseKey) ?? 0;
        keyCounts.set(baseKey, index + 1);
        const key = `${baseKey}#${index}`;

        elements[key] = {
          tag,
          role,
          testId: testId || null,
          text,
          selectorHint: cssSelectorHint(el),
          rect: {
            x: round2(rect.x),
            y: round2(rect.y),
            width: round2(rect.width),
            height: round2(rect.height),
          },
          styles,
        };
      }

      return {
        urlPath: window.location.pathname,
        viewport: {
          width: window.innerWidth,
          height: window.innerHeight,
        },
        elementCount: Object.keys(elements).length,
        elements,
      };
    },
    {
      selectors: ORACLE_SELECTORS,
      styleProps: ORACLE_STYLE_PROPS,
      containerRoles: Array.from(CONTAINER_ROLES),
      containerTags: Array.from(CONTAINER_TAGS),
    },
  );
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
  if (trimmed.startsWith('role:')) {
    return entry.role === trimmed.slice(5);
  }
  return entry.tag === trimmed.toLowerCase();
}

export function isIgnoredEntry(key, entry, ignoreSelectors, ignoreMatchers = []) {
  if (ignoreMatchers.some((matcher) => matcher(key, entry))) return true;
  return ignoreSelectors.some((sel) => matchesIgnoreSelector(entry, sel));
}

function compareSemanticProps(key, b, c, diffs) {
  for (const prop of ['role', 'text']) {
    if (b[prop] !== c[prop]) {
      diffs.push({ key, kind: 'semantic', property: prop, expected: b[prop], actual: c[prop] });
    }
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
    if (isIgnoredEntry(key, b || c, ignoreSelectors, ignoreMatchers)) {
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
