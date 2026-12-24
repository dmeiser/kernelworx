import { mkdir, readdir, rm, writeFile } from 'node:fs/promises';
import { basename, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const srcDir = join(import.meta.dirname, '..', 'tofu', 'application', 'appsync', 'js-resolvers');
const outDir = join(import.meta.dirname, '..', 'tofu', 'application', 'appsync', 'dist');

export const bundleOptions = {
    bundle: true,
    platform: 'neutral',
    target: 'es2020',
    format: 'esm',
    external: ['@aws-appsync/utils'],
};

export const minifiedBundleOptions = { ...bundleOptions, minifyWhitespace: true };

// Keep minifySyntax off: it rewrites statements into sequence expressions and !0/!1 forms
// that are not exercised in any existing APPSYNC_JS 1.0.0 resolver bundle.
export const identifierMinifiedBundleOptions = {
    ...minifiedBundleOptions,
    minifyIdentifiers: true,
};

/**
 * The range AppSync accepts for one function or resolver `code` string, counted in bytes:
 * the AWS provider validates the attribute with `validation.StringLenBetween(1, 32768)`, so
 * 1 is the lower bound the empty bundle test asserts and this is the upper one.
 */
export const APPSYNC_CODE_MAX = 32768;

export const CODE_MINIFY_TRIGGER = Math.floor(APPSYNC_CODE_MAX * 0.75);

export const CODE_IDENTIFIER_MINIFY_TRIGGER = Math.floor(APPSYNC_CODE_MAX * 0.85);

export function codeByteLength(code) {
    return Buffer.byteLength(code, 'utf8');
}

export const MAX_TABLE_NAME_BYTES = 255;

const TEMPLATE_INTERPOLATION = /(?<!\$)\$\{([^}]*)\}/g;

export function measureArtifactBytes(code, { kind = 'file', placeholders = [] } = {}) {
    const templateBytes = codeByteLength(code);
    if (kind !== 'templatefile') {
        return { bytes: templateBytes, templateBytes, undeclared: [] };
    }
    const declared = new Set(placeholders);
    const undeclared = new Set();
    const expanded = code.replace(TEMPLATE_INTERPOLATION, (whole, rawName) => {
        const name = String(rawName).trim();
        if (!declared.has(name)) {
            undeclared.add(whole);
            return whole;
        }
        return 'x'.repeat(MAX_TABLE_NAME_BYTES);
    });
    return { bytes: codeByteLength(expanded), templateBytes, undeclared: [...undeclared] };
}

export async function renderArtifact(esbuild, entryPoint) {
    const plain = await esbuild.build({ ...bundleOptions, entryPoints: [entryPoint], write: false });
    const code = plain.outputFiles[0].text;
    if (codeByteLength(code) <= CODE_MINIFY_TRIGGER) {
        return { code, minified: false, identifiersMinified: false };
    }
    const stripped = await esbuild.build({ ...minifiedBundleOptions, entryPoints: [entryPoint], write: false });
    const strippedCode = stripped.outputFiles[0].text;
    if (codeByteLength(strippedCode) <= CODE_IDENTIFIER_MINIFY_TRIGGER) {
        return { code: strippedCode, minified: true, identifiersMinified: false };
    }
    const idMinified = await esbuild.build({
        ...identifierMinifiedBundleOptions,
        entryPoints: [entryPoint],
        write: false,
    });
    return { code: idMinified.outputFiles[0].text, minified: true, identifiersMinified: true };
}

async function loadEsbuild() {
    try {
        return await import('esbuild');
    } catch {
        console.error(
            "Could not load 'esbuild'. Run `npm ci` at the repo root first, then retry."
        );
        process.exit(1);
    }
}

async function build() {
    let esbuild = await loadEsbuild();

    const files = await readdir(srcDir, { withFileTypes: true });
    const entryPoints = files
        .filter(f => f.isFile() && f.name.endsWith('.js') && !f.name.endsWith('.test.js'))
        .map(f => join(srcDir, f.name));

    if (entryPoints.length === 0) {
        console.error(`No .js entry points found in ${srcDir}; refusing to replace dist/.`);
        process.exit(1);
    }

    await rm(outDir, { recursive: true, force: true });
    await mkdir(outDir, { recursive: true });

    const stripped = [];
    const idsMinified = [];
    for (const entryPoint of entryPoints) {
        const { code, minified, identifiersMinified } = await renderArtifact(esbuild, entryPoint);
        if (identifiersMinified) {
            idsMinified.push(basename(entryPoint));
        } else if (minified) {
            stripped.push(basename(entryPoint));
        }
        await writeFile(join(outDir, basename(entryPoint)), code);
    }

    if (stripped.length > 0 || idsMinified.length > 0) {
        const notes = [];
        if (stripped.length > 0) {
            notes.push(
                `whitespace and comments stripped above ${CODE_MINIFY_TRIGGER} bytes: ${stripped.join(', ')}`
            );
        }
        if (idsMinified.length > 0) {
            notes.push(
                `identifiers minified above ${CODE_IDENTIFIER_MINIFY_TRIGGER} bytes: ${idsMinified.join(', ')}`
            );
        }
        console.log(`Resolvers bundled successfully (${notes.join('; ')})`);
        return;
    }
    console.log('Resolvers bundled successfully');
}

const invokedAsProgram = process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url);
if (invokedAsProgram) {
    build().catch(err => {
        console.error(err);
        process.exit(1);
    });
}
