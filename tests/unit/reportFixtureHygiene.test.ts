import { describe, test, expect } from 'vitest';
import { existsSync, readFileSync, readdirSync, statSync } from 'fs';
import { join } from 'path';
import { fileURLToPath } from 'url';

const __dirname = fileURLToPath(new URL('.', import.meta.url));
const REPO_ROOT = join(__dirname, '..', '..');

const FIXTURE_PATHS: readonly string[] = [
  'frontend/tests/reportFixtures',
  'tests/e2e/fixtures',
  'tests/unit/show_sell_fixtures.py',
  'tests/unit/show_sell_sales_fixtures.py',
  'tests/unit/show_sell_finalization_fixtures.py',
  'tests/unit/show_sell_stock_fixtures.py',
];

interface Offense {
  file: string;
  rule: string;
  line: number;
}

const DETECTION_RULES: readonly (readonly [string, RegExp])[] = [
  ['aws-access-key-id', /\bAKIA[0-9A-Z]{16}\b/g],
  ['private-key', /-----BEGIN [A-Z ]*PRIVATE KEY-----/g],
  ['github-token', /\bgh(?:p|o|u|s|r)_[A-Za-z0-9]{20,}\b/g],
  ['jwt', /\beyJ[A-Za-z0-9_-]{16,}\.eyJ[A-Za-z0-9_-]{16,}\./g],
  ['google-api-key', /\bAIza[0-9A-Za-z_-]{35}\b/g],
  [
    'secret-assignment',
    /\b[\w.-]*(?:secret|password|passwd|passphrase|api[_-]?key|access[_-]?key|private[_-]?key|token)[\w.-]*\s*[:=]\s*["'][^"']{6,}["']/gi,
  ],
  [
    'live-phone-number',
    /(?<!\d)(?:\+?1[-. ]?)?\(?[2-9]\d{2}\)?[-. ]?(?!555[-. ]?01\d{2})(?:\d{3}[-. ]\d{4}|\d{7})(?!\d)/g,
  ],
  ['card-number', /\b(?:\d{13,19}|\d{4} \d{4} \d{4}(?: \d{1,4})?)\b/g],
];

const EMAIL_RE = /[A-Za-z0-9._%+-]+@([A-Za-z0-9][A-Za-z0-9.-]*)/g;

function reservedEmailHost(host: string): boolean {
  const name = host.toLowerCase().replace(/\.$/, '');
  return /\.(invalid|test|example)$/.test(name) || /^example\.(com|net|org)$/.test(name) || /(^|\.)kernelworx\.app$/.test(name);
}

const TEXT_FIXTURE_EXTENSIONS = ['.ts', '.py', '.ics', '.json', '.md', '.txt', '.toml'];

function filesUnder(relativePath: string): string[] {
  const absolute = join(REPO_ROOT, relativePath);
  if (!statSync(absolute).isDirectory()) return [relativePath];
  const found: string[] = [];
  for (const entry of readdirSync(absolute, { withFileTypes: true })) {
    const child = `${relativePath}/${entry.name}`;
    if (entry.isDirectory()) found.push(...filesUnder(child));
    else if (TEXT_FIXTURE_EXTENSIONS.some((extension) => entry.name.endsWith(extension)) && !entry.name.endsWith('.test.ts')) {
      found.push(child);
    }
  }
  return found;
}

export function fixtureFiles(): string[] {
  return FIXTURE_PATHS.flatMap(filesUnder);
}

export function fixtureOffenses(relativePath: string, source: string): Offense[] {
  const offenses: Offense[] = [];
  const lineOf = (offset: number): number => 1 + (source.slice(0, offset).match(/\n/g)?.length ?? 0);
  for (const [rule, pattern] of DETECTION_RULES) {
    for (const found of source.matchAll(pattern)) {
      offenses.push({ file: relativePath, rule, line: lineOf(found.index) });
    }
  }
  for (const found of source.matchAll(EMAIL_RE)) {
    if (reservedEmailHost(found[1])) continue;
    offenses.push({ file: relativePath, rule: 'live-email-domain', line: lineOf(found.index) });
  }
  return offenses;
}

describe('reporting fixtures carry no real customer data or credentials (§7.4.7)', () => {
  test('every fixture tree the guard owns is still where the guard says it is', () => {
    for (const path of FIXTURE_PATHS) {
      expect(existsSync(join(REPO_ROOT, path)), `${path} is missing`).toBe(true);
    }
  });

  test('the committed reporting fixtures are synthetic', () => {
    const offenses = fixtureFiles().flatMap((file) => fixtureOffenses(file, readFileSync(join(REPO_ROOT, file), 'utf8')));
    const where = offenses.map((offense) => `${offense.file}:${offense.line} (${offense.rule})`);
    expect(offenses, `fixture content a real customer or a credential could come from: ${where.join(', ')}`).toEqual([]);
  });

  test('each detector fires on a fixture that has drifted into real data (failing fixtures)', () => {
    const drifted = [
      'customerEmail: "real.customer@acme-hardware.com",',
      'phone: "303-867-5309",',
      'card: "4111 1111 1111 1111",',
      'aws_key = "AKIAIOSFODNN7EXAMPLE"',
      'password = "hunter2-fixture-secret"',
    ].join('\n');
    const rules = new Set(fixtureOffenses('fixture.ts', drifted).map((offense) => offense.rule));
    expect(rules.has('aws-access-key-id')).toBe(true);
    expect(rules.has('live-email-domain')).toBe(true);
    expect(rules.has('live-phone-number')).toBe(true);
    expect(rules.has('card-number')).toBe(true);
    expect(rules.has('secret-assignment')).toBe(true);

    const credentials = [
      '-----BEGIN RSA PRIVATE KEY-----',
      'ghp_abcdefghijklmnopqrstuvwxyz0123456789',
      'eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.sig',
      /* cspell:disable-next-line - a Google API key shape: AIza plus 35 characters */
      'AIzaabcdefghijklmnopqrstuvwxyz012345678',
    ];
    credentials.forEach((value, index) => {
      expect(fixtureOffenses('fixture.ts', value).length, `credential shape ${String(index)}`).toBeGreaterThan(0);
    });

    const assignments = [
      'AWS_SECRET_ACCESS_KEY = "a-fixture-shaped-secret-value"',
      'CLIENT_SECRET = "a-fixture-looking-client-secret"',
      'app.config.api_key: "live-key-value"',
      'refreshToken = "a-live-refresh-value"',
    ];
    assignments.forEach((line, index) => {
      const rules = new Set(fixtureOffenses('fixture.ts', line).map((offense) => offense.rule));
      expect(rules.has('secret-assignment'), `credential assignment ${String(index)}`).toBe(true);
    });

    const phoneNumbers = [
      'phone: "303-867-5309"',
      'phone: "(303) 867-5309"',
      'phone: "303.867.5309"',
      'phone: "3038675309"',
      'phone: "+1 303 867 5309"',
      'phone: "+13038675309"',
    ];
    phoneNumbers.forEach((line, index) => {
      const rules = new Set(fixtureOffenses('fixture.ts', line).map((offense) => offense.rule));
      expect(rules.has('live-phone-number'), `phone form ${String(index)}`).toBe(true);
    });
  });

  test('a fired detector names the place, never the secret (failing fixture)', () => {
    const leaked = 'AWS_SECRET_ACCESS_KEY = "a-fixture-shaped-secret-value"';
    const offenses = fixtureOffenses('payments/fixtures.ts', leaked);
    expect(offenses).toHaveLength(1);
    expect(offenses[0]).toEqual({ file: 'payments/fixtures.ts', rule: 'secret-assignment', line: 1 });
    expect(JSON.stringify(offenses), 'the log must not reproduce the credential').not.toContain('a-fixture-shaped-secret-value');
    expect(fixtureOffenses('fixture.ts', `# a comment\n${leaked}`)[0].line).toBe(2);
  });

  test('synthetic fixture content stays clean (passing fixture)', () => {
    const synthetic = [
      'customerName: "Customer 007 Fixture"',
      'phone: "303-555-0142"',
      'phone: "(303) 555-0177"',
      'phone: "+1 303 555 0188"',
      'email: "avery-fixture@example.com"',
      'address: "123 Example Ave, Aurora, CO 80010"',
      'generatedAt: "2026-11-16T04:00:00.000Z"',
      'continuationToken = str(page["NextContinuationToken"])',
      'amountCents: 10002000',
    ].join('\n');
    expect(fixtureOffenses('fixture.ts', synthetic)).toEqual([]);
  });
});
