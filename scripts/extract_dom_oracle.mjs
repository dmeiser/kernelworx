import fs from 'node:fs/promises';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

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
  'button',
  '[role="button"]',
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

const CONTAINER_ROLES = new Set(['main', 'banner', 'navigation', 'region', 'card', 'article', 'dialog']);
const CONTAINER_TAGS = new Set(['main', 'header', 'nav', 'section', 'article']);

function parsePx(value) {
  if (typeof value !== 'string') return null;
  const match = /^(-?\d+(?:\.\d+)?)px$/.exec(value.trim());
  return match ? Number(match[1]) : null;
}

export async function extractDomOracle(page) {
  return page.evaluate(
    ({ selectors, styleProps }) => {
      const round2 = (n) => Math.round(n * 100) / 100;
      const isVisible = (el) => {
        const style = window.getComputedStyle(el);
        if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') {
          return false;
        }
        const rect = el.getBoundingClientRect();
        return rect.width > 0 && rect.height > 0;
      };
      const semanticRole = (el) => {
        const explicit = el.getAttribute('role');
        if (explicit) return explicit;
        const tag = el.tagName.toLowerCase();
        if (tag === 'header') return 'banner';
        if (tag === 'nav') return 'navigation';
        if (tag === 'main') return 'main';
        if (tag === 'footer') return 'contentinfo';
        if (/^h[1-6]$/.test(tag)) return 'heading';
        if (tag === 'button') return 'button';
        if (tag === 'select') return 'combobox';
        if (tag === 'textarea') return 'textbox';
        if (tag === 'input') return el.getAttribute('type') === 'checkbox' ? 'checkbox' : 'textbox';
        if (tag === 'th') return 'columnheader';
        if (tag === 'td') return 'cell';
        if (tag === 'dialog') return 'dialog';
        if (el.classList.contains('MuiCard-root') || el.classList.contains('kw-card')) return 'card';
        return tag;
      };
      const shortText = (el) => {
        const raw =
          el.getAttribute('aria-label') ||
          el.getAttribute('placeholder') ||
          el.textContent ||
          '';
        return raw.replace(/\s+/g, ' ').trim().slice(0, 64);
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
        const testId = el.getAttribute('data-testid') || '';
        const text = shortText(el);
        const baseKey = testId ? `testid:${testId}` : `${role}|${tag}|${text || '-'}`;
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
    { selectors: ORACLE_SELECTORS, styleProps: ORACLE_STYLE_PROPS },
  );
}

function isContainerEntry(entry) {
  return CONTAINER_ROLES.has(entry.role) || CONTAINER_TAGS.has(entry.tag);
}

export function isIgnoredEntry(key, entry, ignoreSelectors, ignoreMatchers = []) {
  for (const matcher of ignoreMatchers) {
    if (matcher(key, entry)) return true;
  }
  for (const sel of ignoreSelectors) {
    const trimmed = sel.trim();
    if (!trimmed) continue;
    if (entry.selectorHint === trimmed) return true;
    if (trimmed.startsWith('[data-testid="') && trimmed.endsWith('"]')) {
      const tid = trimmed.slice(14, -2);
      if (entry.testId === tid) return true;
    }
    if (trimmed.startsWith('text:') && entry.text && !isContainerEntry(entry) && entry.text.includes(trimmed.slice(5))) {
      return true;
    }
    if (trimmed.startsWith('role:') && entry.role === trimmed.slice(5)) {
      return true;
    }
    if (entry.tag === trimmed.toLowerCase()) {
      return true;
    }
  }
  return false;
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
  const rectAxes = ['x', 'y', 'width', 'height'];

  const allKeys = new Set([...Object.keys(baseElements), ...Object.keys(candidateElements)]);
  for (const key of allKeys) {
    const b = baseElements[key];
    const c = candidateElements[key];
    const ref = b || c;
    if (isIgnoredEntry(key, ref, ignoreSelectors, ignoreMatchers)) {
      ignoredKeys.push(key);
      continue;
    }
    if (!b) {
      diffs.push({ key, kind: 'added', expected: null, actual: c });
      continue;
    }
    if (!c) {
      diffs.push({ key, kind: 'missing', expected: b, actual: null });
      continue;
    }
    for (const prop of ['tag', 'role', 'text']) {
      if (b[prop] !== c[prop]) {
        diffs.push({ key, kind: 'semantic', property: prop, expected: b[prop], actual: c[prop] });
      }
    }
    for (const axis of rectAxes) {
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
    for (const prop of ORACLE_STYLE_PROPS) {
      const bv = b.styles[prop];
      const cv = c.styles[prop];
      if (bv === cv) continue;
      const bPx = parsePx(bv);
      const cPx = parsePx(cv);
      if (bPx !== null && cPx !== null && Math.abs(bPx - cPx) <= tolerancePx) {
        continue;
      }
      diffs.push({
        key,
        kind: 'style',
        property: prop,
        expected: bv,
        actual: cv,
      });
    }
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

function parseCliArgs(argv) {
  const args = { _: [] };
  for (let i = 0; i < argv.length; i += 1) {
    const token = argv[i];
    if (token.startsWith('--')) {
      const name = token.slice(2);
      const next = argv[i + 1];
      if (next && !next.startsWith('--')) {
        args[name] = next;
        i += 1;
      } else {
        args[name] = true;
      }
    } else {
      args._.push(token);
    }
  }
  return args;
}

async function runCli() {
  const args = parseCliArgs(process.argv.slice(2));
  const [command, first, second] = args._;
  if (command !== 'compare' || !first || !second) {
    console.error('Usage: node scripts/extract_dom_oracle.mjs compare <baseline.json> <candidate.json> [--tolerance 0.5] [--ignore sel1,sel2]');
    process.exitCode = 2;
    return;
  }
  const [baseRaw, candidateRaw] = await Promise.all([
    fs.readFile(path.resolve(first), 'utf8'),
    fs.readFile(path.resolve(second), 'utf8'),
  ]);
  const tolerancePx = args.tolerance !== undefined ? Number(args.tolerance) : 0.5;
  const ignoreSelectors = typeof args.ignore === 'string' ? args.ignore.split(',') : [];
  const result = compareDomOracles(JSON.parse(baseRaw), JSON.parse(candidateRaw), {
    tolerancePx,
    ignoreSelectors,
  });
  console.log(JSON.stringify(result, null, 2));
  process.exitCode = result.match ? 0 : 1;
}

if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) {
  await runCli();
}
