import { readdir, readFile, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { join, relative, resolve } from 'node:path';

const repoRoot = resolve(import.meta.dirname, '..');
const frontendSrcDir = join(repoRoot, 'frontend', 'src');
const frontendPackageJson = join(repoRoot, 'frontend', 'package.json');
const internalSvgIconsDir = join(repoRoot, 'frontend', 'node_modules', '@mui', 'material', 'internal', 'svg-icons');
const jsonOutputPath = join(repoRoot, 'src', 'utils', 'mui_icons.json');
const tsOutputPath = join(repoRoot, 'frontend', 'src', 'lib', 'muiIcons.ts');

const SUPPLEMENTAL_ICONS = [
  'ArrowDropDown',
  'CheckBox',
  'CheckBoxOutlineBlank',
  'ErrorOutline',
  'IndeterminateCheckBox',
  'InfoOutlined',
  'KeyboardArrowLeft',
  'KeyboardArrowRight',
  'MoreHoriz',
  'RadioButtonChecked',
  'ReportProblemOutlined',
  'SuccessOutlined',
];

const ICON_NAME_RE = /^[A-Za-z_][A-Za-z0-9_]*$/;

const NAMED_IMPORT_RE = /import\s+(?!type\s)\{([^}]+)\}\s+from\s+['"]@mui\/icons-material['"]/g;
const DEFAULT_IMPORT_RE =
  /import\s+(?!type\s)[A-Za-z0-9_$]+\s+from\s+['"]@mui\/icons-material\/([A-Za-z0-9_$-]+)['"]/g;
const SVG_TAG_RE = /<svg\b([^>]*)>([\s\S]*?)<\/svg>/i;
const VIEW_BOX_ATTR_RE = /\bviewBox=["']([^"']+)["']/i;
const VIEW_BOX_VALUE_RE = /^-?\d+(?:\.\d+)?(?:\s+-?\d+(?:\.\d+)?){3}$/;
const TAG_RE = /<(\/?)([A-Za-z][A-Za-z0-9:_-]*)([^>]*?)(\/?)>/g;
const ATTR_RE = /([A-Za-z_:][A-Za-z0-9_.:-]*)\s*=\s*(?:"([^"]*)"|'([^']*)')/g;
const FORBIDDEN_CONSTRUCT_RE = /<!--|<!\[|<\?|<!doctype/i;

const ALLOWED_SVG_TAGS = new Set(['path', 'circle', 'rect', 'polygon', 'polyline', 'line', 'ellipse', 'g']);
const ALLOWED_SVG_ATTRS = new Set([
  'd',
  'cx',
  'cy',
  'r',
  'rx',
  'ry',
  'x',
  'y',
  'x1',
  'y1',
  'x2',
  'y2',
  'width',
  'height',
  'points',
  'fill',
  'fill-opacity',
  'fill-rule',
  'clip-rule',
  'opacity',
  'transform',
  'stroke',
  'stroke-width',
  'stroke-linecap',
  'stroke-linejoin',
]);
const UNSAFE_ATTR_VALUE_RE = /url\(|javascript:/i;

export function compareCodePoints(a, b) {
  if (a < b) {
    return -1;
  }
  return a > b ? 1 : 0;
}

async function collectSourceFiles(dir) {
  const entries = await readdir(dir, { recursive: true, withFileTypes: true });
  return entries
    .filter(
      (entry) =>
        entry.isFile() &&
        (entry.name.endsWith('.ts') || entry.name.endsWith('.tsx')) &&
        !entry.name.includes('.test.'),
    )
    .map((entry) => join(entry.parentPath, entry.name))
    .sort(compareCodePoints);
}

function collectNamedImports(source, names) {
  for (const match of source.matchAll(NAMED_IMPORT_RE)) {
    for (const rawSpecifier of match[1].split(',')) {
      const specifier = rawSpecifier.trim();
      if (!specifier || specifier.startsWith('type ')) {
        continue;
      }
      const original = specifier.split(/\s+as\s+/)[0].trim();
      if (original && original !== 'SvgIconComponent') {
        names.add(original);
      }
    }
  }
}

export function discoverIconsInSource(source) {
  const names = new Set();
  collectNamedImports(source, names);
  for (const match of source.matchAll(DEFAULT_IMPORT_RE)) {
    names.add(match[1]);
  }
  return names;
}

function validateSvgAttributes(iconName, tagName, rawAttrs) {
  const stripped = rawAttrs.replace(ATTR_RE, '').trim();
  if (stripped.length > 0) {
    throw new Error(`Icon "${iconName}" tag <${tagName}> has unsupported attribute syntax: ${stripped}`);
  }
  for (const match of rawAttrs.matchAll(ATTR_RE)) {
    const attrName = match[1].toLowerCase();
    const value = match[2] !== undefined ? match[2] : match[3];
    if (!ALLOWED_SVG_ATTRS.has(attrName) || UNSAFE_ATTR_VALUE_RE.test(value)) {
      throw new Error(`Icon "${iconName}" tag <${tagName}> contains disallowed attribute "${match[1]}"`);
    }
  }
}

function updateTagStack(iconName, stack, isClosing, isSelfClosing, tagName) {
  if (isClosing) {
    const open = stack.pop();
    if (open !== tagName) {
      throw new Error(`Icon "${iconName}" has mismatched closing tag </${tagName}>`);
    }
    return;
  }
  if (!isSelfClosing) {
    stack.push(tagName);
  }
}

export function validateSvgGeometry(iconName, inner) {
  if (FORBIDDEN_CONSTRUCT_RE.test(inner)) {
    throw new Error(`Icon "${iconName}" contains disallowed SVG construct`);
  }
  const textRemainder = inner.replace(TAG_RE, '');
  if (textRemainder.includes('<') || textRemainder.includes('>') || textRemainder.trim().length > 0) {
    throw new Error(`Icon "${iconName}" contains unexpected text or malformed tag markup`);
  }
  const stack = [];
  let tagCount = 0;
  for (const match of inner.matchAll(TAG_RE)) {
    const isClosing = match[1] === '/';
    const tagName = match[2].toLowerCase();
    const rawAttrs = match[3];
    const isSelfClosing = match[4] === '/';
    if (!ALLOWED_SVG_TAGS.has(tagName)) {
      throw new Error(`Icon "${iconName}" uses disallowed SVG tag <${match[2]}>`);
    }
    if (isClosing && (rawAttrs.trim().length > 0 || isSelfClosing)) {
      throw new Error(`Icon "${iconName}" has malformed closing tag </${match[2]}>`);
    }
    if (!isClosing) {
      validateSvgAttributes(iconName, match[2], rawAttrs);
    }
    updateTagStack(iconName, stack, isClosing, isSelfClosing, tagName);
    tagCount += 1;
  }
  if (tagCount === 0 || stack.length > 0) {
    throw new Error(`Icon "${iconName}" has empty or unbalanced SVG markup`);
  }
}

function parseSvgMarkup(iconName, markup) {
  const svgMatch = SVG_TAG_RE.exec(markup);
  if (!svgMatch) {
    throw new Error(`Icon "${iconName}" did not render an <svg> element`);
  }
  const inner = svgMatch[2].trim();
  if (!inner) {
    throw new Error(`Icon "${iconName}" rendered empty inner SVG markup`);
  }
  const viewBoxMatch = VIEW_BOX_ATTR_RE.exec(svgMatch[1]);
  const viewBox = viewBoxMatch ? viewBoxMatch[1].trim() : '0 0 24 24';
  if (!VIEW_BOX_VALUE_RE.test(viewBox)) {
    throw new Error(`Icon "${iconName}" has invalid viewBox "${viewBox}"`);
  }
  validateSvgGeometry(iconName, inner);
  return { viewBox, inner };
}

function loadIconModule(requireFromFrontend, iconName) {
  try {
    return requireFromFrontend(`@mui/icons-material/${iconName}`);
  } catch {
    // SuccessOutlined exists only under @mui/material/internal/svg-icons (blocked by package exports).
    const fallbackPath = join(internalSvgIconsDir, `${iconName}.js`);
    try {
      return requireFromFrontend(fallbackPath);
    } catch (err) {
      throw new Error(`Failed to resolve icon "${iconName}": ${err.message}`);
    }
  }
}

function renderIcon(requireFromFrontend, React, renderToStaticMarkup, iconName) {
  if (!ICON_NAME_RE.test(iconName)) {
    throw new Error(`Invalid icon name: ${iconName}`);
  }
  const mod = loadIconModule(requireFromFrontend, iconName);
  const Icon = mod?.default ?? mod;
  if (!Icon) {
    throw new Error(`Icon "${iconName}" resolved to an empty export`);
  }
  const markup = renderToStaticMarkup(React.createElement(Icon));
  return parseSvgMarkup(iconName, markup);
}

function toSingleQuotedTsLiteral(value) {
  return `'${String(value)
    .replaceAll('\\', '\\\\')
    .replaceAll("'", "\\'")
    .replaceAll('\n', '\\n')
    .replaceAll('\r', '\\r')}'`;
}

function buildTsModule(sortedNames, manifest) {
  const lines = ['export const MUI_ICONS = {'];
  for (const name of sortedNames) {
    if (!ICON_NAME_RE.test(name)) {
      throw new Error(`Invalid icon name: ${name}`);
    }
    const entry = manifest[name];
    lines.push(`  ${name}: {`);
    lines.push(`    viewBox: ${toSingleQuotedTsLiteral(entry.viewBox)},`);
    lines.push(`    body: ${toSingleQuotedTsLiteral(entry.inner)},`);
    lines.push('  },');
  }
  lines.push('} as const;');
  lines.push('');
  lines.push('export type MuiIconName = keyof typeof MUI_ICONS;');
  lines.push('');
  lines.push('export function getMuiIcon(name: MuiIconName): { readonly viewBox: string; readonly body: string } {');
  lines.push('  if (!Object.hasOwn(MUI_ICONS, name)) {');
  lines.push('    throw new RangeError(`Unknown icon: ${String(name)}`);');
  lines.push('  }');
  lines.push('  return MUI_ICONS[name];');
  lines.push('}');
  lines.push('');
  return lines.join('\n');
}

async function main() {
  const files = await collectSourceFiles(frontendSrcDir);
  const discoveredNames = new Set();
  for (const file of files) {
    const content = await readFile(file, 'utf8');
    for (const name of discoverIconsInSource(content)) {
      discoveredNames.add(name);
    }
  }

  if (discoveredNames.size === 0) {
    throw new Error(`No @mui/icons-material imports found under ${relative(repoRoot, frontendSrcDir)}`);
  }

  const iconNames = new Set([...discoveredNames, ...SUPPLEMENTAL_ICONS]);
  const sortedNames = [...iconNames].sort(compareCodePoints);

  const requireFromFrontend = createRequire(frontendPackageJson);
  const React = requireFromFrontend('react');
  const { renderToStaticMarkup } = requireFromFrontend('react-dom/server');

  const manifest = {};
  for (const iconName of sortedNames) {
    manifest[iconName] = renderIcon(requireFromFrontend, React, renderToStaticMarkup, iconName);
  }

  await writeFile(jsonOutputPath, `${JSON.stringify(manifest, null, 2)}\n`, 'utf8');
  await writeFile(tsOutputPath, buildTsModule(sortedNames, manifest), 'utf8');
  console.log(
    `Extracted ${sortedNames.length} MUI icons to ${relative(repoRoot, jsonOutputPath)} and ${relative(repoRoot, tsOutputPath)}`,
  );
}

const isMain = process.argv[1] !== undefined && resolve(process.argv[1]) === import.meta.filename;
if (isMain) {
  main().catch((err) => {
    console.error(err);
    process.exit(1);
  });
}
