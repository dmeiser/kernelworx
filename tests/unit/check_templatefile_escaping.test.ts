import { describe, it, expect } from 'vitest';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, dirname, resolve, relative } from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = dirname(fileURLToPath(import.meta.url));
const ROOT_DIR = join(__dirname, '..', '..');
const APPSYNC_MODULE_DIR = join(ROOT_DIR, 'tofu', 'application', 'modules', 'appsync');

interface TemplatefileUse {
    tfFile: string;
    sourceFile: string;
    allowedPlaceholders: string[];
    emptyVarsMap: boolean;
}

function moduleTerraformFiles(dir: string): string[] {
    return readdirSync(dir)
        .filter((f) => f.endsWith('.tf'))
        .map((f) => join(dir, f))
        .filter((f) => statSync(f).isFile())
        .sort();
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

function stripHclComments(content: string): string {
    return content
        .split('\n')
        .filter((line) => !/^\s*(#|\/\/)/.test(line))
        .join('\n');
}

function templatefileCallCount(): number {
    return moduleTerraformFiles(APPSYNC_MODULE_DIR).reduce(
        (total, tfFile) => total + stripHclComments(readFileSync(tfFile, 'utf8')).split('templatefile(').length - 1,
        0,
    );
}

function templatefileUses(): TemplatefileUse[] {
    const uses: TemplatefileUse[] = [];
    const call = /templatefile\(\s*"([^"]+)"\s*,\s*\{([\s\S]*?)\}/g;

    for (const tfFile of moduleTerraformFiles(APPSYNC_MODULE_DIR)) {
        const content = stripHclComments(readFileSync(tfFile, 'utf8'));
        for (const match of content.matchAll(call)) {
            const [, path, varsBody] = match;
            const fileName = path.slice(path.lastIndexOf('/') + 1);
            const allowedPlaceholders = [...varsBody.matchAll(/(^|\n)\s*([A-Za-z_][A-Za-z0-9_]*)\s*=/g)].map((m) => m[2]);
            uses.push({
                tfFile: tfFile.slice(ROOT_DIR.length + 1),
                sourceFile: join(SOURCE_DIR, fileName),
                allowedPlaceholders,
                emptyVarsMap: varsBody.trim() === '',
            });
        }
    }
    return uses;
}

function unescapedInterpolations(content: string): { line: number; text: string; name: string }[] {
    return content
        .split('\n')
        .flatMap((lineText, index) =>
            [...lineText.matchAll(/(?<!\$)\$\{([^}]*)\}/g)].map((m) => ({
                line: index + 1,
                text: m[0],
                name: m[1].trim(),
            })),
        );
}

function localImports(file: string): string[] {
    const content = readFileSync(file, 'utf8');
    const specifiers = [...content.matchAll(/(?:from|import)\s+['"](\.[^'"]+)['"]/g)].map((m) => m[1]);
    return specifiers.map((spec) => resolve(dirname(file), spec));
}

function bundledFiles(entry: string): string[] {
    const seen = new Set<string>();
    const queue = [entry];
    while (queue.length > 0) {
        const file = queue.shift() as string;
        if (seen.has(file)) {
            continue;
        }
        seen.add(file);
        queue.push(...localImports(file));
    }
    return [...seen];
}

describe('templatefile()-loaded resolvers only interpolate declared placeholders (#570)', () => {
    const uses = templatefileUses();

    it('captures every templatefile() call site declared in the module', () => {
        expect(uses.length).toBe(templatefileCallCount());
        for (const use of uses) {
            expect(use.sourceFile.endsWith('.js'), `${use.tfFile} has a non-literal resolver filename`).toBe(true);
            expect(() => statSync(use.sourceFile), `${use.tfFile} names a missing ${use.sourceFile}`).not.toThrow();
            expect(
                use.allowedPlaceholders.length > 0 || use.emptyVarsMap,
                `${use.tfFile} declares a placeholders map that could not be parsed`,
            ).toBe(true);
        }
    });

    for (const use of uses) {
        const name = relative(ROOT_DIR, use.sourceFile);
        it(`${use.tfFile} keeps ${name} (and the modules it inlines) free of unescaped \${...}`, () => {
            const files = bundledFiles(use.sourceFile);
            const offenders = files.flatMap((file) =>
                unescapedInterpolations(readFileSync(file, 'utf8'))
                    .filter((match) => !use.allowedPlaceholders.includes(match.name))
                    .map((match) => relative(ROOT_DIR, file) + ':' + match.line + ': ' + match.text),
            );
            expect(
                offenders,
                use.tfFile +
                    ' loads ' + name +
                    ' with templatefile(), which interpolates every ${...} sequence in the source (and in' +
                    ' every local module esbuild inlines into it) as a Terraform expression, failing every' +
                    ' plan/apply with "Invalid expression". Allowed placeholders: ' +
                    (use.allowedPlaceholders.map((p) => '${' + p + '}').join(', ') || '(none)') +
                    '. Escape a literal ${ as $${...}, or load the resolver with file() instead.',
            ).toEqual([]);
        });
    }
});
