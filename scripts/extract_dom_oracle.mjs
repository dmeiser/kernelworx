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

const BOX_STYLE_PROPS = ['borderRadius', 'backgroundColor', 'boxShadow'];
const PADDING_STYLE_PROPS = ['paddingTop', 'paddingRight', 'paddingBottom', 'paddingLeft'];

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
  '.MuiDrawer-paper',
  '.kw-drawer',
  '[role="navigation"]',
  'a[href]',
  'button',
  '[role="button"]',
  '[role="tab"]',
  '[data-testid]',
  'input:not([type="hidden"])',
  'select',
  'textarea',
  '[role="combobox"]',
  '[role="checkbox"]',
  '[role="radio"]',
  '[role="switch"]',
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
const LOOPBACK_ORIGIN_RE = /https?:\/\/(?:127\.0\.0\.1|localhost|\[::1\]):\d+(?=\/|$)/g;

export function sanitizeOracleText(raw) {
  return String(raw || '')
    .replace(ZERO_WIDTH_RE, '')
    .replace(LOOPBACK_ORIGIN_RE, 'http://127.0.0.1:0')
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, 64);
}

export function resolveSemanticRole({
  tag,
  explicitRole,
  inputType,
  hasHref,
  isCard,
  isSwitch,
  isDrawerNav,
}) {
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
  if (isSwitch) return 'switch';
  if (tag === 'input') {
    const normalizedType = String(inputType || '').toLowerCase();
    if (normalizedType === 'checkbox') return 'checkbox';
    if (normalizedType === 'radio') return 'radio';
    return 'textbox';
  }
  if (isCard) return 'card';
  if (isDrawerNav) return 'navigation';
  return 'generic';
}

export function buildOracleBaseKey({ testId, role, label, isContainer }) {
  if (testId) return `testid:${testId}`;
  if (isContainer) return `${role}|${label || 'container'}`;
  return `${role}|${label || '-'}`;
}

export function formatComboboxLabel({ label = '', value = '', placeholder = '' }) {
  const cleanLabel = sanitizeOracleText(label);
  const cleanValue = sanitizeOracleText(value);
  const cleanPlaceholder = sanitizeOracleText(placeholder);
  if (cleanLabel && cleanValue && !cleanLabel.includes(cleanValue)) {
    return sanitizeOracleText(`${cleanLabel}: ${cleanValue}`);
  }
  return cleanLabel || cleanValue || cleanPlaceholder;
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

function buildElementLabel(raw, role, isContainer) {
  const ariaLabel = sanitizeOracleText(raw.accessibleName || raw.ariaLabel);
  if (isContainer) return ariaLabel;
  if (role === 'combobox') {
    return formatComboboxLabel({
      label: raw.accessibleName || raw.ariaLabel,
      value: raw.comboboxValue,
      placeholder: raw.placeholder,
    });
  }
  if (role === 'textbox') {
    return sanitizeOracleText(raw.accessibleName || raw.ariaLabel || raw.placeholder || raw.textContent || '');
  }
  return sanitizeOracleText(raw.accessibleName || raw.ariaLabel || raw.textContent || raw.placeholder || '');
}

export async function extractDomOracle(page) {
  const snapshot = await page.evaluate(
    ({ selectors, styleProps, boxStyleProps, paddingStyleProps, containerRoles, containerTags }) => {
      const containerRoleSet = new Set(containerRoles);
      const containerTagSet = new Set(containerTags);
      const skipTextTags = new Set(['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEMPLATE']);
      const inlineDisplays = new Set([
        'inline',
        'inline-block',
        'inline-flex',
        'inline-grid',
        'inline-table',
        'contents',
      ]);
      const embeddedControlTags = new Set(['SELECT', 'OPTION', 'OPTGROUP', 'TEXTAREA', 'INPUT', 'BUTTON']);
      const round2 = (n) => Math.round(n * 100) / 100;

      const isVisible = (el) => {
        if (!el) return false;
        const style = window.getComputedStyle(el);
        if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') {
          return false;
        }
        const rect = el.getBoundingClientRect();
        return rect.width > 0 && rect.height > 0;
      };

      const intersectsViewport = (rect) =>
        rect.right > 0 && rect.bottom > 0 && rect.left < window.innerWidth && rect.top < window.innerHeight;

      const pickPaintedSurface = (wrapper, isSwitchWrapper) => {
        if (isSwitchWrapper) return wrapper.querySelector('.MuiSwitch-track, .kw-switch-track') || wrapper;
        if (wrapper.matches('.MuiCheckbox-root, .MuiRadio-root, .kw-checkbox, .kw-radio')) {
          return wrapper.querySelector('svg') || wrapper;
        }
        return wrapper;
      };

      const extractVisibleText = (
        root,
        { skipAriaHidden = false, includeHiddenRoot = false, skipEmbeddedControls = false } = {},
      ) => {
        if (!root) return '';
        const parts = [];
        const walk = (node, isRoot) => {
          if (node.nodeType === 3) {
            parts.push(node.nodeValue || '');
            return;
          }
          if (node.nodeType !== 1) return;
          if (skipTextTags.has(node.tagName)) return;
          if (!isRoot && skipEmbeddedControls && embeddedControlTags.has(node.tagName)) return;
          if (!isRoot && skipAriaHidden && node.getAttribute('aria-hidden') === 'true') return;
          const cs = window.getComputedStyle(node);
          if (!(isRoot && includeHiddenRoot) && (cs.display === 'none' || cs.visibility === 'hidden')) return;
          if (!isRoot && node.tagName === 'SELECT') {
            const opt = node.selectedOptions?.[0];
            const selectedText = opt ? extractVisibleText(opt) : '';
            if (selectedText.trim()) parts.push(' ', selectedText, ' ');
            return;
          }
          if (node.tagName === 'BR') {
            parts.push(' ');
            return;
          }
          const isBlock = !isRoot && !inlineDisplays.has(cs.display);
          if (isBlock) parts.push(' ');
          for (const child of node.childNodes) {
            walk(child, false);
          }
          if (isBlock) parts.push(' ');
        };
        walk(root, true);
        return parts.join('');
      };

      const resolveAccessibleName = (el, { isCombobox = false } = {}) => {
        // cspell:ignore labelledby
        const labelledBy = el.getAttribute('aria-labelledby');
        if (labelledBy && labelledBy.trim()) {
          const parts = labelledBy
            .trim()
            .split(/\s+/)
            .map((id) => {
              const target = document.getElementById(id);
              if (!target) return '';
              if (isCombobox && (target === el || el.contains(target))) return '';
              return extractVisibleText(target, {
                skipAriaHidden: true,
                includeHiddenRoot: true,
                skipEmbeddedControls: true,
              });
            })
            .filter((s) => s.trim());
          if (parts.length > 0) return parts.join(' ');
        }

        const ariaLabel = el.getAttribute('aria-label');
        if (ariaLabel && ariaLabel.trim()) return ariaLabel;

        if (el.labels && el.labels.length > 0) {
          const parts = Array.from(el.labels)
            .map((lbl) => extractVisibleText(lbl, { skipAriaHidden: true, skipEmbeddedControls: true }))
            .filter((s) => s.trim());
          if (parts.length > 0) return parts.join(' ');
        }

        const formControl = el.closest('.MuiFormControl-root, .kw-field');
        if (formControl) {
          const fcLabel = formControl.querySelector(':scope > label');
          if (fcLabel) {
            const text = extractVisibleText(fcLabel, { skipAriaHidden: true, skipEmbeddedControls: true });
            if (text.trim()) return text;
          }
        }
        return '';
      };

      const seen = new Set();
      const seenControlWrappers = new Set();
      const rawElements = [];
      const nodes = Array.from(document.querySelectorAll(selectors));

      for (const el of nodes) {
        if (seen.has(el)) continue;

        const tag = el.tagName.toLowerCase();
        const explicitRole = el.getAttribute('role') || '';
        const inputType = tag === 'input' ? (el.getAttribute('type') || '').toLowerCase() : '';
        const isDrawerNav = el.classList.contains('MuiDrawer-paper') || el.classList.contains('kw-drawer');
        const isCard = el.classList.contains('MuiCard-root') || el.classList.contains('kw-card');

        if (isDrawerNav) {
          if (el.closest('[aria-hidden="true"]') || el.closest('.MuiModal-hidden') || el.closest('[hidden]')) continue;
          if (!isVisible(el)) continue;
          if (!intersectsViewport(el.getBoundingClientRect())) continue;
        }

        // Skip MUI's hidden duplicate select input when a visible combobox represents the same field box.
        if (el.classList.contains('MuiSelect-nativeInput')) {
          const fieldBox = el.closest('.MuiInputBase-root, .kw-input-box');
          const visibleCombobox = fieldBox?.querySelector('[role="combobox"]');
          if (visibleCombobox && isVisible(visibleCombobox)) continue;
        }

        const isCheckLike =
          inputType === 'checkbox' ||
          inputType === 'radio' ||
          explicitRole === 'checkbox' ||
          explicitRole === 'radio' ||
          explicitRole === 'switch';
        const isSwitchWrapper = isCheckLike && Boolean(el.closest('.MuiSwitch-root, .kw-switch'));
        const muiControlWrapper = isCheckLike
          ? el.closest('.MuiSwitch-root, .kw-switch') ||
            el.closest('.MuiCheckbox-root, .kw-checkbox') ||
            el.closest('.MuiRadio-root, .kw-radio') ||
            el.closest('.MuiButtonBase-root')
          : null;

        if (muiControlWrapper) {
          if (seenControlWrappers.has(muiControlWrapper)) continue;
          const elStyle = window.getComputedStyle(el);
          if (elStyle.display === 'none' || elStyle.visibility === 'hidden') continue;
          if (!isVisible(muiControlWrapper)) continue;
          seenControlWrappers.add(muiControlWrapper);
        } else if (!isDrawerNav && !isVisible(el)) {
          continue;
        }

        seen.add(el);

        const isFieldControl =
          explicitRole === 'combobox' ||
          tag === 'select' ||
          tag === 'textarea' ||
          (tag === 'input' && !isCheckLike);
        const inputBox = isFieldControl ? el.closest('.MuiInputBase-root, .kw-input-box') : null;
        let geometryEl = inputBox || el;
        if (muiControlWrapper) {
          const paintedSurface = pickPaintedSurface(muiControlWrapper, isSwitchWrapper);
          geometryEl = isVisible(paintedSurface) ? paintedSurface : muiControlWrapper;
        }
        const rect = geometryEl.getBoundingClientRect();
        const controlComputed = window.getComputedStyle(el);
        const geometryComputed = geometryEl === el ? controlComputed : window.getComputedStyle(geometryEl);

        const styles = {};
        for (const prop of styleProps) {
          styles[prop] = controlComputed[prop];
        }
        if (geometryEl !== el) {
          for (const prop of boxStyleProps) {
            styles[prop] = geometryComputed[prop];
          }
          for (const prop of paddingStyleProps) {
            if (inputBox && (prop === 'paddingLeft' || prop === 'paddingRight')) {
              const gp = Number.parseFloat(geometryComputed[prop]) || 0;
              const cp = Number.parseFloat(controlComputed[prop]) || 0;
              styles[prop] = `${round2(gp + cp)}px`;
            } else {
              styles[prop] = geometryComputed[prop];
            }
          }
        }

        const isCombobox = tag === 'select' || explicitRole === 'combobox';
        let comboboxValue = '';
        if (isCombobox) {
          if (tag === 'select') {
            const selectedOption = el.selectedOptions ? el.selectedOptions[0] : null;
            comboboxValue = selectedOption ? extractVisibleText(selectedOption) : el.value || '';
          } else if (tag === 'input') {
            comboboxValue = el.value || '';
          } else {
            comboboxValue = extractVisibleText(el);
          }
        }

        let accessibleName = resolveAccessibleName(el, { isCombobox });
        if (!accessibleName && muiControlWrapper && el !== muiControlWrapper) {
          accessibleName = resolveAccessibleName(muiControlWrapper, { isCombobox });
        } else if (!accessibleName && muiControlWrapper && el === muiControlWrapper) {
          const innerInput = muiControlWrapper.querySelector('input');
          if (innerInput) accessibleName = resolveAccessibleName(innerInput, { isCombobox });
        }

        const skipTextContent =
          tag === 'dialog' ||
          isCard ||
          isDrawerNav ||
          (isCheckLike && tag === 'input') ||
          isCombobox ||
          containerTagSet.has(tag) ||
          containerRoleSet.has(explicitRole);

        rawElements.push({
          tag,
          explicitRole,
          inputType,
          hasHref: tag === 'a' && el.hasAttribute('href'),
          isCard,
          isSwitch: isSwitchWrapper && (inputType === 'checkbox' || explicitRole === 'switch'),
          isDrawerNav,
          testId: el.getAttribute('data-testid') || '',
          id: el.getAttribute('id') || '',
          ariaLabel: el.getAttribute('aria-label') || '',
          accessibleName,
          placeholder: el.getAttribute('placeholder') || '',
          comboboxValue,
          textContent: skipTextContent ? '' : extractVisibleText(el),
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
      boxStyleProps: BOX_STYLE_PROPS,
      paddingStyleProps: PADDING_STYLE_PROPS,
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
      isSwitch: raw.isSwitch,
      isDrawerNav: raw.isDrawerNav,
    });
    const isContainer = isContainerEntry({ role, tag: raw.tag });
    const text = buildElementLabel(raw, role, isContainer);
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

export function matchesIgnoreSelector(entry, sel, key = '') {
  const trimmed = sel.trim();
  if (!trimmed) return false;
  if (trimmed.startsWith('key=')) {
    return key === trimmed.slice(4);
  }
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
  return ignoreSelectors.some((sel) => matchesIgnoreSelector(entry, sel, key));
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

function compareRect(key, b, c, tolerancePx, diffs, allowedAxisRanges = null) {
  for (const axis of RECT_AXES) {
    const signedDelta = Math.round((c.rect[axis] - b.rect[axis]) * 100) / 100;
    const absDelta = Math.abs(signedDelta);
    if (absDelta <= tolerancePx) continue;
    const range = allowedAxisRanges?.[axis];
    if (range) {
      const min = range.min ?? -Infinity;
      const max = range.max ?? Infinity;
      if (signedDelta >= min - tolerancePx && signedDelta <= max + tolerancePx) {
        continue;
      }
    }
    diffs.push({
      key,
      kind: 'rect',
      property: axis,
      expected: b.rect[axis],
      actual: c.rect[axis],
      delta: Math.round(absDelta * 100) / 100,
    });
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

function collectAllowedAxisRanges(key, b, c, reflowRules) {
  if (!reflowRules || reflowRules.length === 0) return null;
  let merged = null;
  for (const rule of reflowRules) {
    if (!rule?.selector || !rule.axes) continue;
    const matched =
      (b && matchesIgnoreSelector(b, rule.selector, key)) || (c && matchesIgnoreSelector(c, rule.selector, key));
    if (!matched) continue;
    merged = { ...(merged || {}), ...rule.axes };
  }
  return merged;
}

function compareElement(key, b, c, tolerancePx, diffs, allowedAxisRanges = null) {
  if (!b) {
    diffs.push({ key, kind: 'added', expected: null, actual: c });
    return;
  }
  if (!c) {
    diffs.push({ key, kind: 'missing', expected: b, actual: null });
    return;
  }
  compareSemanticProps(key, b, c, diffs);
  compareRect(key, b, c, tolerancePx, diffs, allowedAxisRanges);
  compareStyles(key, b, c, tolerancePx, diffs);
}

export function compareDomOracles(
  baseline,
  candidate,
  { tolerancePx = 0.5, ignoreSelectors = [], ignoreMatchers = [], reflowRules = [] } = {},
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
    const allowedAxisRanges = collectAllowedAxisRanges(key, b, c, reflowRules);
    compareElement(key, b, c, tolerancePx, diffs, allowedAxisRanges);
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
