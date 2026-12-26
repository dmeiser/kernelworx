import { describe, it, expect } from 'vitest';
import { execFileSync } from 'node:child_process';
import { cpSync, mkdirSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, dirname, resolve, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import * as esbuild from 'esbuild';
import { MAX_TABLE_NAME_BYTES, renderArtifact } from '../../scripts/build-resolvers.mjs';

const __dirname = dirname(fileURLToPath(import.meta.url));
const ROOT_DIR = join(__dirname, '..', '..');
const APPSYNC_MODULE_DIR = join(ROOT_DIR, 'tofu', 'application', 'modules', 'appsync');

interface Banned {
    name: string;
    pattern: RegExp;
    instead: string;
}

const NUMBER_METHODS: Banned = {
    name: 'Number methods outside isFinite/isNaN',
    pattern: /Number\.(?!isFinite\b|isNaN\b)[A-Za-z]/,
    instead: 'Number.isFinite or Number.isNaN',
};

const UNSUPPORTED_METHODS: Banned = {
    name: 'unsupported String/Number methods outside the APPSYNC_JS runtime list',
    pattern:
        /(^|[^A-Za-z0-9_$.])(parseInt|parseFloat)\s*\(|\.(charCodeAt|codePointAt|fromCharCode|fromCodePoint|substr|padStart|padEnd|repeat|trimLeft|trimRight|localeCompare|toLocaleLowerCase|toLocaleUpperCase|toLocaleString|normalize|toFixed|toExponential|toPrecision)\s*\(/,
    instead: 'charAt(0) + indexOf over the digit alphabet, or substring/slice/trim',
};

const BANNED: Banned[] = [
    {
        name: 'the primitive-conversion globals (String/Number/Boolean/BigInt/Symbol)',
        pattern: /(^|[^A-Za-z0-9_$.])(String|Number|Boolean|BigInt|Symbol)\s*\(/,
        instead: 'a `value + \'\'` concatenation, or a `typeof` check plus the value itself',
    },
    NUMBER_METHODS,
    // Deploy 50662669079 failed UpdateFunction on charCodeAt in order_sort_key.js (ADR-0007).
    UNSUPPORTED_METHODS,
    {
        name: 'Function.prototype call/apply/bind, and hasOwnProperty',
        pattern: /\.(call|apply|bind|hasOwnProperty)\s*\(|(^|[^A-Za-z0-9_$.])Function\s*\(/,
        instead: 'Object.hasOwn(obj, key) and a direct method call',
    },
    {
        name: 'Array.prototype.sort with a comparator',
        pattern: /\.sort\(\s*[^\s)]/,
        instead: 'a sort of the values as they already compare',
    },
    {
        name: 'a regular expression (RegExp, .match, .search)',
        pattern: /(^|[^A-Za-z0-9_$.])RegExp\s*\(|\.(match|search)\s*\(/,
        instead: 'indexOf/substring/split/startsWith/endsWith, or a Java-style pattern string where one is accepted',
    },
    {
        name: 'the classic for (init; condition; afterthought) loop',
        pattern: /\bfor\s*(?:await\s+)?\([^)]*;[^)]*;/,
        instead: 'for-of, for-in, or an array method',
    },
    {
        name: 'the while or do-while loop',
        pattern: /(^|[^A-Za-z0-9_$.])(while|do)\s*\(/,
        instead: 'for-of, or an explicit bounded sequence of steps',
    },
    {
        name: 'try / catch / finally / throw / continue',
        pattern: /(^|[^A-Za-z0-9_$.])(try|catch|finally|throw|continue)\b/,
        instead: 'util.error(...) and the error fields on ctx.error / ctx.prev.error',
    },
    {
        name: 'the ++ / -- / ~ unary operators',
        pattern: /(\+\+|--(?![>=]))|(?<![!~=<>])~(?!=)/,
        instead: '`x = x + 1`',
    },
    {
        name: 'async, await, a promise, or a constructor',
        pattern: /(^|[^A-Za-z0-9_$.])(async|await|Promise|new\s+[A-Za-z])/,
        instead: 'one datastore call per function, sequenced by the pipeline',
    },
    {
        name: 'the Date global',
        pattern: /(^|[^A-Za-z0-9_$.])Date\b/,
        instead: 'util.time.nowISO8601() or util.dynamodb.epochMilliSecondsToISO8601(...)',
    },
];

const IN_OPERATOR = /[A-Za-z0-9_$)\]]\s+in\s+[A-Za-z0-9_$'"`[(.]/;

const REGEX_CAN_START = /[({[,=:!&|?;]$/;
const REGEX_KEYWORD_BEFORE =
    /(?:^|[^A-Za-z0-9_$])(?:return|typeof|instanceof|case|do|else|in|of|new|void|delete|yield|await)$/;

function regexLiteralOn(line: string): string | null {
    for (let at = 0; at < line.length; at += 1) {
        if (line[at] !== '/') {
            continue;
        }
        const before = line.slice(0, at).trimEnd();
        if (!before || !(REGEX_CAN_START.test(before) || REGEX_KEYWORD_BEFORE.test(before))) {
            continue;
        }
        let scan = at + 1;
        let insideClass = false;
        while (scan < line.length) {
            const char = line[scan];
            if (char === '\\') {
                scan += 2;
                continue;
            }
            if (char === '[') {
                insideClass = true;
            } else if (char === ']') {
                insideClass = false;
            } else if (char === '/' && !insideClass) {
                break;
            }
            scan += 1;
        }
        if (scan > at + 1 && scan < line.length) {
            return line.slice(at, scan + 1);
        }
    }
    return null;
}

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

const CODE_SOURCE = /(?:templatefile|file)\(\s*"\$\{local\.js_resolvers_dir\}\/([^"]+?)"/g;

function declaredCodeSourceCount(): number {
    let callSites = 0;
    let hashInputs = 0;
    for (const tfFile of moduleTerraformFiles(APPSYNC_MODULE_DIR)) {
        const content = stripHclComments(readFileSync(tfFile, 'utf8'));
        callSites += content.split('js_resolvers_dir}/').length - 1;
        hashInputs += content.split('filesha256("${local.js_resolvers_dir}/').length - 1;
    }
    return callSites - hashInputs;
}

function resolverEntryFiles(): string[] {
    const entries = new Set<string>();
    for (const tfFile of moduleTerraformFiles(APPSYNC_MODULE_DIR)) {
        for (const match of stripHclComments(readFileSync(tfFile, 'utf8')).matchAll(CODE_SOURCE)) {
            const fileName = match[1];
            expect(fileName.endsWith('.js'), `${tfFile} has a non-literal resolver filename`).toBe(true);
            const sourceFile = join(SOURCE_DIR, fileName);
            expect(() => statSync(sourceFile), `${tfFile} names a missing ${sourceFile}`).not.toThrow();
            entries.add(sourceFile);
        }
    }
    return [...entries].sort();
}

function localImports(file: string): string[] {
    const specifiers = [...readFileSync(file, 'utf8').matchAll(/(?:from|import)\s+['"](\.[^'"]+)['"]/g)].map((m) => m[1]);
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

function stripNonCode(content: string): string[] {
    const lines: string[] = [];
    let current = '';
    let i = 0;
    const n = content.length;
    while (i < n) {
        const char = content[i];
        const next = content[i + 1];
        if (char === '/' && next === '/') {
            while (i < n && content[i] !== '\n') {
                i += 1;
            }
            continue;
        }
        if (char === '/' && next === '*') {
            i += 2;
            while (i < n && !(content[i] === '*' && content[i + 1] === '/')) {
                if (content[i] === '\n') {
                    lines.push(current);
                    current = '';
                }
                i += 1;
            }
            i += 2;
            continue;
        }
        if (char === '"' || char === "'" || char === '`') {
            const quote = char;
            i += 1;
            while (i < n && content[i] !== quote) {
                if (content[i] === '\\') {
                    i += 1;
                }
                if (content[i] === '\n') {
                    lines.push(current);
                    current = '';
                }
                i += 1;
            }
            // Keep a separator so adjacent `+` in minified string concatenation does not fuse into `++`.
            current += ' ';
            i += 1;
            continue;
        }
        if (char === '\n') {
            lines.push(current);
            current = '';
            i += 1;
            continue;
        }
        current += char;
        i += 1;
    }
    lines.push(current);
    return lines;
}

function lineExcerpt(line: string, at = 0, radius = 80): string {
    const trimmed = line.trim();
    if (trimmed.length <= radius * 2) {
        return trimmed;
    }
    const start = Math.max(0, at - radius);
    const end = Math.min(line.length, at + radius);
    return `${start > 0 ? '...' : ''}${line.slice(start, end).trim()}${end < line.length ? '...' : ''}`;
}

function scanCode(label: string, content: string): string[] {
    const found: string[] = [];
    stripNonCode(content).forEach((line, index) => {
        const lineText = line.trimEnd();
        if (!lineText) {
            return;
        }
        const where = `${label}:${index + 1}`;
        for (const banned of BANNED) {
            const match = banned.pattern.exec(lineText);
            if (match) {
                found.push(`${where}: ${banned.name} — use ${banned.instead} (found: ${lineExcerpt(lineText, match.index)})`);
            }
        }
        if (IN_OPERATOR.test(lineText) && !/\bfor\s*\(/.test(lineText)) {
            found.push(`${where}: the in operator — use Object.hasOwn(...) (found: ${lineExcerpt(lineText)})`);
        }
        const literal = regexLiteralOn(lineText);
        if (literal) {
            found.push(
                `${where}: a regular-expression literal ${literal} — the runtime supports no regular expressions; use ` +
                    `indexOf/substring/split/startsWith/endsWith (found: ${lineExcerpt(lineText)})`,
            );
        }
    });
    return found;
}

function offenders(file: string): string[] {
    return scanCode(relative(ROOT_DIR, file), readFileSync(file, 'utf8'));
}

describe('the guard itself (#570-class miss)', () => {
    it('sees a regular-expression literal and not a division', () => {
        const flagged = [
            'const match = raw.match(/\\[([^\\]]*)\\]/);',
            'const r = /re/.test(x);',
            'return /x/.source;',
            'if (/^A/.test(v)) {',
            'foo(a, /re/.test(b));',
        ];
        const divisions = [
            'const ratio = total / count;',
            'const q = (1 / 2) + (a) / (b);',
            'const t = s.split(",").length / 2;',
            'return { share: paid / total };',
        ];
        for (const line of flagged) {
            expect(regexLiteralOn(line), line).not.toBeNull();
        }
        for (const line of divisions) {
            expect(regexLiteralOn(line), line).toBeNull();
        }
    });

    it('reports the constructs that took down deploy run 43759285075', () => {
        const lines = [
            'return String(guard.activeUnitCampaignId);',
            'const match = String((error && error.message) || "").match(/\\[([^\\]]*)\\]/);',
            'for (let i = 0; i < parts.length; i++) {',
        ];
        const found = lines.flatMap((line) =>
            BANNED.filter((banned) => banned.pattern.test(line)).map((banned) => banned.name),
        );
        for (const expected of [
            'the primitive-conversion globals (String/Number/Boolean/BigInt/Symbol)',
            'a regular expression (RegExp, .match, .search)',
            'the classic for (init; condition; afterthought) loop',
            'the ++ / -- / ~ unary operators',
        ]) {
            expect(found, expected).toContain(expected);
        }
        expect(regexLiteralOn(lines[1])).not.toBeNull();
    });

    it('flags the charCodeAt twoDigits shape from deploy run 50662669079', () => {
        const flagged = [
            'const high = value.charCodeAt(0) - 48;',
            'const low = value.charCodeAt(1) - 48;',
            'const code = value.codePointAt(0);',
            'const stamp = value.substr(0, 10);',
            'const padded = value.padStart(2, "0");',
            'const mask = "0".repeat(6);',
            'const whole = value.toFixed(2);',
            'const n = parseInt(value, 10);',
        ];
        for (const line of flagged) {
            const found = BANNED.filter((banned) => banned.pattern.test(line)).map((banned) => banned.name);
            expect(found, line).toContain('unsupported String/Number methods outside the APPSYNC_JS runtime list');
        }
        const accepted = [
            'return value.substring(0, 3);',
            'if (parsedMs === null || isNaN(parsedMs)) {',
            'const high = "0123456789".indexOf(value.charAt(0));',
        ];
        for (const line of accepted) {
            const found = BANNED.filter((banned) => banned.pattern.test(line)).map((banned) => banned.name);
            expect(found, line).toEqual([]);
        }
    });

    it('scans a minified bundle line and excerpts only the offending window', () => {
        const minified = `import{util}from"@aws-appsync/utils";${'a'.repeat(500)};const high=value.charCodeAt(0)-48;export{high};`;
        const found = scanCode('bundle:minified.js', minified);
        expect(found.length).toBeGreaterThan(0);
        expect(found[0]).toContain('unsupported String/Number methods outside the APPSYNC_JS runtime list');
        expect(found[0]).toContain('value.charCodeAt(0)-48');
        expect(found[0].length).toBeLessThan(500);
    });

    it('does not confuse minified string concatenation with the ++ operator', () => {
        const minified = 'if(e.quantity<s){I.error("Quantity of "+e.quantity+" is below "+s,"CONFLICT")}';
        expect(scanCode('bundle:concat.js', minified)).toEqual([]);
    });
});

describe('APPSYNC_JS resolver code avoids constructs the runtime rejects', () => {
    const entries = resolverEntryFiles();

    it('captures every JS resolver code source the module declares', () => {
        const parsedCallSites = moduleTerraformFiles(APPSYNC_MODULE_DIR).reduce(
            (total, tfFile) => total + (stripHclComments(readFileSync(tfFile, 'utf8')).match(CODE_SOURCE) || []).length,
            0,
        );
        expect(
            parsedCallSites,
            `the module declares ${declaredCodeSourceCount()} JS resolver code sources but this test parsed ${parsedCallSites}`,
        ).toBe(declaredCodeSourceCount());
        expect(entries.length, 'distinct resolver entry files behind those call sites').toBeGreaterThan(0);
    });

    it('scans the lib/ modules esbuild inlines, not just the entry files', () => {
        const scanned = new Set(entries.flatMap(bundledFiles));
        const entryOnly = new Set(entries);
        let inlined = 0;
        for (const file of scanned) {
            if (!entryOnly.has(file)) {
                inlined += 1;
            }
        }
        expect(inlined, 'no lib/ module was reached from any entry file — the import walk is broken').toBeGreaterThan(
            0,
        );
    });

    const scanned = new Map<string, string[]>();
    for (const entry of entries) {
        for (const file of bundledFiles(entry)) {
            if (!scanned.has(file)) {
                scanned.set(file, offenders(file));
            }
        }
    }

    for (const [file, found] of [...scanned.entries()].sort()) {
        it(`${relative(ROOT_DIR, file)} loads as APPSYNC_JS`, () => {
            expect(
                found,
                'APPSYNC_JS 1.0.0 refuses this code at CreateFunction/UpdateFunction with ' +
                    '"BadRequestException: The code contains one or more errors." (deploy run 43759285075 lost ' +
                    'the dev deploy this way). See ' +
                    'https://docs.aws.amazon.com/appsync/latest/devguide/supported-features.html',
            ).toEqual([]);
        });
    }
});

function templatefilePlaceholdersByEntry(): Map<string, Set<string>> {
    const map = new Map<string, Set<string>>();
    const call = /templatefile\(\s*"\$\{local\.js_resolvers_dir\}\/([^"]+?)"\s*,\s*\{([\s\S]*?)\}\s*\)/g;
    for (const tfFile of moduleTerraformFiles(APPSYNC_MODULE_DIR)) {
        for (const match of stripHclComments(readFileSync(tfFile, 'utf8')).matchAll(call)) {
            const [, fileName, varsBody] = match;
            const entry = join(SOURCE_DIR, fileName);
            const names = map.get(entry) ?? new Set<string>();
            for (const entryMatch of varsBody.matchAll(/(^|\n)\s*([A-Za-z_][A-Za-z0-9_]*)\s*=/g)) {
                names.add(entryMatch[2]);
            }
            map.set(entry, names);
        }
    }
    return map;
}

function expandDeclaredTemplatefile(code: string, placeholders?: Set<string>): string {
    if (!placeholders || placeholders.size === 0) {
        return code;
    }
    return code.replace(/(?<!\$)\$\{([^}]*)\}/g, (whole, rawName) =>
        placeholders.has(String(rawName).trim()) ? 'x'.repeat(MAX_TABLE_NAME_BYTES) : whole,
    );
}

describe('the rendered AppSync bundles avoid constructs the runtime rejects', () => {
    it(
        'scans every esbuild artifact (with templatefile placeholders expanded) using the full APPSYNC_JS ruleset',
        async () => {
            const entries = resolverEntryFiles();
            const placeholdersByEntry = templatefilePlaceholdersByEntry();
            const names = entries.map((entry) => relative(SOURCE_DIR, entry));
            for (const orderWriter of ['create_order_fn.js', 'update_order_fn.js', 'create_public_order_fn.js']) {
                expect(names, `${orderWriter} must be declared in the AppSync module`).toContain(orderWriter);
            }
            const breaches: string[] = [];
            for (const entry of entries) {
                const { code } = await renderArtifact(esbuild, entry);
                const expanded = expandDeclaredTemplatefile(code, placeholdersByEntry.get(entry));
                const label = `bundle:${relative(SOURCE_DIR, entry)}`;
                breaches.push(...scanCode(label, expanded));
            }
            expect(
                breaches,
                'APPSYNC_JS validates the rendered bundle at CreateFunction/UpdateFunction (deploy run 50662669079 ' +
                    'failed on value.charCodeAt in the minified create_order_fn bundle). Offenders:\n' +
                    breaches.join('\n'),
            ).toEqual([]);
        },
        180000,
    );

    it('executes the bundled and identifier-minified create_order_fn.js request/response exports against its unit tests', async () => {
        const entry = join(SOURCE_DIR, 'create_order_fn.js');
        const { code, minified, identifiersMinified } = await renderArtifact(esbuild, entry);
        expect(minified).toBe(true);
        expect(identifiersMinified).toBe(true);

        const scratch = join(tmpdir(), `appsync-create-order-bundle-${process.pid}-${Date.now()}`);
        mkdirSync(scratch, { recursive: true });
        try {
            for (const item of ['lib', '__mocks__', 'register-loader.mjs', 'test-loader.mjs', 'create_order_fn.test.js']) {
                cpSync(join(SOURCE_DIR, item), join(scratch, item), { recursive: true });
            }
            writeFileSync(join(scratch, 'create_order_fn.js'), code);

            const output = execFileSync(
                'node',
                ['--import', './register-loader.mjs', '--test', 'create_order_fn.test.js'],
                { cwd: scratch, encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'] },
            );
            expect(output).toContain('pass');
        } finally {
            rmSync(scratch, { recursive: true, force: true });
        }
    });
});
