import { describe, it, expect } from 'vitest';
import { readFileSync, readdirSync, statSync, mkdirSync, writeFileSync, rmSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { tmpdir } from 'node:os';
import * as esbuild from 'esbuild';
import {
    APPSYNC_CODE_MAX,
    CODE_IDENTIFIER_MINIFY_TRIGGER,
    CODE_MINIFY_TRIGGER,
    MAX_TABLE_NAME_BYTES,
    bundleOptions,
    codeByteLength,
    identifierMinifiedBundleOptions,
    measureArtifactBytes,
    minifiedBundleOptions,
    renderArtifact,
} from '../../scripts/build-resolvers.mjs';

const __dirname = dirname(fileURLToPath(import.meta.url));
const ROOT_DIR = join(__dirname, '..', '..');
const APPSYNC_MODULE_DIR = join(ROOT_DIR, 'tofu', 'application', 'modules', 'appsync');

function moduleTerraformFiles(dir: string): string[] {
    return readdirSync(dir)
        .filter((f) => f.endsWith('.tf'))
        .map((f) => join(dir, f))
        .filter((f) => statSync(f).isFile())
        .sort();
}

function stripHclComments(content: string): string {
    return content
        .split('\n')
        .filter((line) => !/^\s*(#|\/\/)/.test(line))
        .join('\n');
}

function resolverSourceDir(): string {
    const variables = readFileSync(join(APPSYNC_MODULE_DIR, 'variables.tf'), 'utf8');
    const match = variables.match(/^\s*js_resolvers_dir\s*=\s*"\$\{path\.module\}\/(\S*?)"\s*$/m);
    if (!match) {
        throw new Error('could not find local.js_resolvers_dir in modules/appsync/variables.tf');
    }
    const bundledDir = join(APPSYNC_MODULE_DIR, match[1]);
    expect(bundledDir.endsWith(join('appsync', 'dist'))).toBe(true);
    return join(dirname(bundledDir), 'js-resolvers');
}

const SOURCE_DIR = resolverSourceDir();

const CODE_CALL =
    /code\s*=\s*(templatefile|file)\(\s*"\$\{local\.js_resolvers_dir\}\/([^"]+)"(?:\s*,\s*\{([\s\S]*?)\})?\s*\)/g;

const VAR_ENTRY = /(^|\n)\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*([^\n]*)/g;

interface CodeArtifact {
    name: string;
    tfFile: string;
    kind: 'file' | 'templatefile';
    placeholders: string[];
}

function codeArtifacts(): CodeArtifact[] {
    const artifacts: CodeArtifact[] = [];
    for (const tfFile of moduleTerraformFiles(APPSYNC_MODULE_DIR)) {
        const content = stripHclComments(readFileSync(tfFile, 'utf8'));
        const relFile = tfFile.slice(ROOT_DIR.length + 1);

        const assignments = [...content.matchAll(/(^|\n)\s*code\s*=/g)].length;
        const namedCallSites = [...content.matchAll(CODE_CALL)];
        expect(namedCallSites.length, `${relFile} has a code assignment this guard cannot name`).toBe(assignments);

        for (const match of namedCallSites) {
            const [, kind, name, varsBody] = match;
            expect(name.endsWith('.js'), `${relFile} has a non-literal resolver filename`).toBe(true);
            expect(() => statSync(join(SOURCE_DIR, name)), `${relFile} names a missing ${name}`).not.toThrow();

            const placeholders: string[] = [];
            if (kind === 'templatefile') {
                expect(varsBody, `${relFile} has a templatefile() call with no vars map this guard can read`).toBeTruthy();
                const entries = [...(varsBody as string).matchAll(VAR_ENTRY)];
                expect(entries.length, `${relFile} declares no placeholders for ${name}`).toBeGreaterThan(0);
                for (const entry of entries) {
                    const [, , placeholder, rawValue] = entry;
                    const value = rawValue.trim().replace(/,+\s*$/, '');
                    expect(
                        /^var\.dynamodb_table_names\.[a-z0-9_]+$/.test(value),
                        `${relFile} binds \${${placeholder}} to ${value || '<nothing>'}; the size guard can only bound a ` +
                            'templatefile() placeholder whose value is var.dynamodb_table_names.<key>',
                    ).toBe(true);
                    placeholders.push(placeholder);
                }
            } else {
                expect(varsBody, `${relFile} has a file() call site with an unexpected trailing body`).toBeFalsy();
            }
            artifacts.push({ name, tfFile: relFile, kind, placeholders });
        }
    }
    return artifacts;
}

function measureArtifact(artifact: CodeArtifact, code: string) {
    return measureArtifactBytes(code, { kind: artifact.kind, placeholders: artifact.placeholders });
}

async function render(name: string): Promise<{ code: string; minified: boolean; identifiersMinified: boolean }> {
    return renderArtifact(esbuild, join(SOURCE_DIR, name));
}

describe('AppSync 32768-byte code limit (deploy run 44236797227)', () => {
    it(
        'renders every function and resolver body inside the range AppSync accepts',
        async () => {
            const artifacts = codeArtifacts();
            expect(artifacts.length, 'AppSync code call sites in the module').toBeGreaterThanOrEqual(200);

            const measured: { name: string; kind: string; bytes: number; templateBytes: number; minified: boolean }[] = [];
            const breaches: string[] = [];
            for (const artifact of artifacts) {
                const { code, minified } = await render(artifact.name);
                const size = measureArtifact(artifact, code);
                measured.push({ name: artifact.name, kind: artifact.kind, ...size, minified });
                if (size.undeclared.length > 0) {
                    breaches.push(
                        `${artifact.name}: ${artifact.tfFile} renders ${size.undeclared.join(', ')} but does not declare ` +
                            'it, so tofu would fail plan and no substitution bound can be trusted for it',
                    );
                }
                if (size.bytes > APPSYNC_CODE_MAX) {
                    breaches.push(
                        `${artifact.name}: ${size.bytes} bytes as deployed (${size.templateBytes} as rendered, ` +
                            `${artifact.kind}, ${size.undeclared.length} undeclared placeholder(s), ` +
                            `${minified ? 'stripped' : 'not stripped'} at build time), named by ${artifact.tfFile}`,
                    );
                }
                expect(size.bytes, `${artifact.name} renders an empty body`).toBeGreaterThan(0);
            }

            measured.sort((a, b) => b.bytes - a.bytes);
            expect(
                breaches,
                `AppSync refuses code outside 1 - ${APPSYNC_CODE_MAX} bytes at CreateFunction time, so a breach fails a ` +
                    'deploy and no PR check. Largest artifacts this branch renders:\n' +
                    measured
                        .slice(0, 5)
                        .map((m) => `  ${m.name}: ${m.bytes} bytes as deployed, ${m.templateBytes} as rendered (${m.kind})`)
                        .join('\n') +
                    `\nThe build strips whitespace and comments above ${CODE_MINIFY_TRIGGER} rendered bytes, and minifies ` +
                    `identifiers (without minifySyntax) above ${CODE_IDENTIFIER_MINIFY_TRIGGER} stripped bytes, so the room ` +
                    'left for templatefile() substitution is the difference. Move the step work into a pipeline function ' +
                    'that still has room, or split it across the steps that do — a resolver hard-caps at 10 functions and ' +
                    'a JS function gets exactly one datastore call, so the cap that bounds the steps bounds the fix too.',
            ).toEqual([]);
        },
        180000,
    );

    it('holds every templatefile() placeholder to the documented DynamoDB name bound', () => {
        expect(MAX_TABLE_NAME_BYTES, 'DynamoDB table names are documented at 3-255 characters').toBe(255);
    });

    it('keeps create_order_fn.js comfortably below the identifier-minify threshold with placeholders intact', async () => {
        const artifact = codeArtifacts().find((a) => a.name === 'create_order_fn.js');
        expect(artifact, 'create_order_fn.js must be declared in the AppSync module').toBeDefined();

        const { code, minified, identifiersMinified } = await render('create_order_fn.js');
        expect(minified).toBe(true);
        expect(identifiersMinified).toBe(true);
        expect(identifierMinifiedBundleOptions.minifySyntax).toBeFalsy();
        const size = measureArtifact(artifact as CodeArtifact, code);
        expect(size.undeclared).toEqual([]);
        expect(size.bytes).toBeLessThanOrEqual(CODE_IDENTIFIER_MINIFY_TRIGGER);
        for (const placeholder of (artifact as CodeArtifact).placeholders) {
            expect(code).toContain('${' + placeholder + '}');
        }
    });
});

describe('the size boundary is the provider boundary, not JavaScript’s', () => {
    it('counts UTF-8 bytes rather than UTF-16 code units', () => {
        expect(codeByteLength('é')).toBe(2);
        expect(codeByteLength('😀')).toBe(4);
        expect(codeByteLength('aé€')).toBe(1 + 2 + 3);
        expect(codeByteLength('é'.repeat(1000))).toBe(2000);
        expect(codeByteLength('é'.repeat(1000))).toBeGreaterThan('é'.repeat(1000).length);
    });

    it('strips a bundle whose bytes cross the trigger while its characters do not', async () => {
        const scratch = join(tmpdir(), `appsync-code-size-${process.pid}-${Date.now()}`);
        mkdirSync(scratch, { recursive: true });
        try {
            const entry = join(scratch, 'multi_byte_fn.js');
            writeFileSync(entry, `/*! ${'é'.repeat(CODE_MINIFY_TRIGGER / 2)} */\nexport const handler = () => ({});\n`);

            const plain = await esbuild.build({
                bundle: true,
                platform: 'neutral',
                target: 'es2020',
                format: 'esm',
                external: ['@aws-appsync/utils'],
                entryPoints: [entry],
                write: false,
            });
            const plainCode = plain.outputFiles[0].text;
            expect(plainCode).toContain('é');
            expect(plainCode.length).toBeLessThan(CODE_MINIFY_TRIGGER);
            expect(codeByteLength(plainCode)).toBeGreaterThan(CODE_MINIFY_TRIGGER);

            const built = await renderArtifact(esbuild, entry);
            expect(built.minified, 'a byte-sized artifact under the character count must still be stripped').toBe(true);
            expect(built.identifiersMinified).toBe(false);
            expect(codeByteLength(built.code)).toBeLessThan(codeByteLength(plainCode));
        } finally {
            rmSync(scratch, { recursive: true, force: true });
        }
    });

    it('escalates to identifier minification (without minifySyntax) only above CODE_IDENTIFIER_MINIFY_TRIGGER', async () => {
        const scratch = join(tmpdir(), `appsync-code-size-id-${process.pid}-${Date.now()}`);
        mkdirSync(scratch, { recursive: true });
        try {
            const buildFixture = (count: number) => {
                const lines = Array.from({ length: count }, (_, i) => {
                    const name = `veryLongLocalIdentifierNameForResolverStep_${i}`;
                    return `  const ${name} = inputValue === null ? false : true; total = total + (${name} ? ${i} : 0);`;
                });
                return `export function request(inputValue) {\n  let total = 0;\n${lines.join('\n')}\n  return total;\n}\n`;
            };

            const midEntry = join(scratch, 'mid_size_fn.js');
            writeFileSync(midEntry, buildFixture(175));
            const midPlain = (await esbuild.build({ ...bundleOptions, entryPoints: [midEntry], write: false }))
                .outputFiles[0].text;
            const midStripped = (
                await esbuild.build({ ...minifiedBundleOptions, entryPoints: [midEntry], write: false })
            ).outputFiles[0].text;
            expect(codeByteLength(midPlain)).toBeGreaterThan(CODE_MINIFY_TRIGGER);
            expect(codeByteLength(midStripped)).toBeLessThanOrEqual(CODE_IDENTIFIER_MINIFY_TRIGGER);

            const midBuilt = await renderArtifact(esbuild, midEntry);
            expect(midBuilt.minified).toBe(true);
            expect(midBuilt.identifiersMinified).toBe(false);
            expect(midBuilt.code).toBe(midStripped);

            const largeEntry = join(scratch, 'large_size_fn.js');
            writeFileSync(largeEntry, buildFixture(195));
            const largeStripped = (
                await esbuild.build({ ...minifiedBundleOptions, entryPoints: [largeEntry], write: false })
            ).outputFiles[0].text;
            const largeIdMinified = (
                await esbuild.build({ ...identifierMinifiedBundleOptions, entryPoints: [largeEntry], write: false })
            ).outputFiles[0].text;
            expect(codeByteLength(largeStripped)).toBeGreaterThan(CODE_IDENTIFIER_MINIFY_TRIGGER);
            expect(identifierMinifiedBundleOptions.minifySyntax).toBeFalsy();

            const largeBuilt = await renderArtifact(esbuild, largeEntry);
            expect(largeBuilt.minified).toBe(true);
            expect(largeBuilt.identifiersMinified).toBe(true);
            expect(largeBuilt.code).toBe(largeIdMinified);
            expect(codeByteLength(largeBuilt.code)).toBeLessThan(codeByteLength(largeStripped));
        } finally {
            rmSync(scratch, { recursive: true, force: true });
        }
    });
});

describe('templatefile() substitution is measured, not estimated', () => {
    it('charges every declared placeholder the documented maximum', () => {
        const placeholders = ['orders_table_name', 'campaigns_table_name', 'table_name'];
        const code = `${'a'.repeat(1000)}${placeholders.map((p) => '${' + p + '}').join('')}`;
        const templateBytes = codeByteLength(code);
        const declaredBytes = placeholders.reduce((sum, p) => sum + codeByteLength('${' + p + '}'), 0);

        const size = measureArtifactBytes(code, { kind: 'templatefile', placeholders });
        expect(size.templateBytes).toBe(templateBytes);
        expect(size.bytes).toBe(templateBytes - declaredBytes + placeholders.length * MAX_TABLE_NAME_BYTES);
        expect(size.undeclared).toEqual([]);
    });

    it('catches an artifact a fixed 64-character allowance would have certified', () => {
        const body = 'a'.repeat(APPSYNC_CODE_MAX - 1000);
        const code = `${body}${'${table_name}'.repeat(10)}`;
        const declared = measureArtifactBytes(code, { kind: 'templatefile', placeholders: ['table_name'] });
        const estimate = codeByteLength(code) - 10 * '${placeholder}'.length + 10 * 64;

        expect(declared.bytes).toBeGreaterThan(APPSYNC_CODE_MAX);
        expect(estimate).toBeLessThan(APPSYNC_CODE_MAX);
    });

    it('leaves a JavaScript template literal in a file() artifact unsubstituted', () => {
        const code = 'export const handler = () => `a${value}b${other}`;';
        const exact = codeByteLength(code);
        expect(measureArtifactBytes(code, { kind: 'file' }).bytes).toBe(exact);
        expect(measureArtifactBytes(code, { kind: 'file', placeholders: ['value'] }).bytes).toBe(exact);
    });

    it('reports an interpolation the call site does not declare', () => {
        const code = 'const t = "${undeclared_table}";';
        const size = measureArtifactBytes(code, { kind: 'templatefile', placeholders: ['table_name'] });
        expect(size.undeclared).toEqual(['${undeclared_table}']);
    });

    it('keeps an escaped $${...} literal at its own length', () => {
        const code = 'const t = "$${notATable}";';
        expect(measureArtifactBytes(code, { kind: 'templatefile', placeholders: [] }).bytes).toBe(codeByteLength(code));
    });
});
