import { readdir, readFile, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { join, relative, resolve } from 'node:path';

const repoRoot = resolve(import.meta.dirname, '..');
const frontendSrcDir = join(repoRoot, 'frontend', 'src');
const frontendPackageJson = join(repoRoot, 'frontend', 'package.json');
const outputPath = join(repoRoot, 'src', 'utils', 'mui_icons.json');

const NAMED_IMPORT_RE =
  /import\s+(?!type\s)\{([^}]+)\}\s+from\s+['"]@mui\/icons-material['"]/g;
const DEFAULT_IMPORT_RE =
  /import\s+(?!type\s)[A-Za-z0-9_$]+\s+from\s+['"]@mui\/icons-material\/([A-Za-z0-9_$-]+)['"]/g;
const SVG_TAG_RE = /<svg\b([^>]*)>([\s\S]*?)<\/svg>/i;
const VIEW_BOX_ATTR_RE = /\bviewBox=["']([^"']+)["']/i;

async function collectSourceFiles(dir) {
  const entries = await readdir(dir, { withFileTypes: true });
  const files = [];
  for (const entry of entries) {
    const fullPath = join(dir, entry.name);
    if (entry.isDirectory()) {
      files.push(...(await collectSourceFiles(fullPath)));
    } else if (
      entry.isFile() &&
      (entry.name.endsWith('.ts') || entry.name.endsWith('.tsx')) &&
      !entry.name.includes('.test.')
    ) {
      files.push(fullPath);
    }
  }
  return files;
}

function discoverIconsInSource(source) {
  const names = new Set();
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
  for (const match of source.matchAll(DEFAULT_IMPORT_RE)) {
    names.add(match[1]);
  }
  return names;
}

function parseSvgMarkup(iconName, markup) {
  const svgMatch = SVG_TAG_RE.exec(markup);
  if (!svgMatch) {
    throw new Error(`Icon "${iconName}" did not render an <svg> element`);
  }
  const attrs = svgMatch[1];
  const inner = svgMatch[2].trim();
  if (!inner) {
    throw new Error(`Icon "${iconName}" rendered empty inner SVG markup`);
  }
  const viewBoxMatch = VIEW_BOX_ATTR_RE.exec(attrs);
  const viewBox = viewBoxMatch ? viewBoxMatch[1] : '0 0 24 24';
  return { viewBox, inner };
}

function renderIcon(requireFromFrontend, React, renderToStaticMarkup, iconName) {
  let mod;
  try {
    mod = requireFromFrontend(`@mui/icons-material/${iconName}`);
  } catch (err) {
    throw new Error(`Failed to resolve @mui/icons-material/${iconName}: ${err.message}`);
  }
  const Icon = mod?.default ?? mod;
  if (!Icon) {
    throw new Error(`Icon "${iconName}" resolved to an empty export`);
  }
  const markup = renderToStaticMarkup(React.createElement(Icon));
  return parseSvgMarkup(iconName, markup);
}

async function main() {
  const files = (await collectSourceFiles(frontendSrcDir)).sort();
  const iconNames = new Set();
  for (const file of files) {
    const content = await readFile(file, 'utf8');
    for (const name of discoverIconsInSource(content)) {
      iconNames.add(name);
    }
  }

  const sortedNames = [...iconNames].sort((a, b) => a.localeCompare(b, 'en'));
  if (sortedNames.length === 0) {
    throw new Error(`No @mui/icons-material imports found under ${relative(repoRoot, frontendSrcDir)}`);
  }

  const requireFromFrontend = createRequire(frontendPackageJson);
  const React = requireFromFrontend('react');
  const { renderToStaticMarkup } = requireFromFrontend('react-dom/server');

  const manifest = {};
  for (const iconName of sortedNames) {
    manifest[iconName] = renderIcon(requireFromFrontend, React, renderToStaticMarkup, iconName);
  }

  await writeFile(outputPath, `${JSON.stringify(manifest, null, 2)}\n`, 'utf8');
  console.log(`Extracted ${sortedNames.length} MUI icons to ${relative(repoRoot, outputPath)}`);
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
