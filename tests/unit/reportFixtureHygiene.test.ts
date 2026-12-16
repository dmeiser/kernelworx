/**
 * §7.4.7 — committed reporting fixtures carry no real customer data or credentials.
 *
 * A reporting fixture has to look like a real dataset or the suites that read it
 * prove nothing: it carries names, phone numbers, street addresses, and rows of
 * money. That is exactly the shape real customer data has, so the line between the
 * two is a rule with a check, not an intention. This guard runs the same detectors
 * over the committed fixture files, and the failing fixtures below show each
 * detector firing — a guard with no failing fixture is a regex nobody read.
 *
 * The rules are the ones the fixtures themselves state:
 *
 *   - no credential of any shape: an AWS access key id, a private key, a GitHub
 *     token, a JWT, a Google API key, or a password/secret assignment;
 *   - no live email domain: every address sits on an RFC 2606 reserved domain
 *     (`example.com`, `.net`, `.org`, `.invalid`, `.test`);
 *   - no live telephone number: every US number uses the fiction exchange 555;
 *   - no payment card number.
 *
 * The fixture surface is a list, not a guess: a new fixture directory is checked
 * when it is added to `FIXTURE_PATHS` below, and the test asserts each path exists,
 * so a renamed fixture tree fails here instead of quietly narrowing the scan.
 */
import { describe, test, expect } from 'vitest';
import { existsSync, readFileSync, readdirSync, statSync } from 'fs';
import { join } from 'path';
import { fileURLToPath } from 'url';

const __dirname = fileURLToPath(new URL('.', import.meta.url));
const REPO_ROOT = join(__dirname, '..', '..');

/** Every committed fixture tree the reporting suites read from. */
const FIXTURE_PATHS: readonly string[] = [
  'frontend/tests/reportFixtures',
  'tests/e2e/fixtures',
  'tests/unit/show_sell_fixtures.py',
  'tests/unit/show_sell_stage4_fixtures.py',
  'tests/unit/show_sell_stage5_fixtures.py',
  'tests/unit/show_sell_stock_fixtures.py',
];

interface Offense {
  file: string;
  rule: string;
  match: string;
}

const DETECTION_RULES: readonly (readonly [string, RegExp])[] = [
  ['aws-access-key-id', /\bAKIA[0-9A-Z]{16}\b/g],
  ['private-key', /-----BEGIN [A-Z ]*PRIVATE KEY-----/g],
  ['github-token', /\bgh(?:p|o|u|s|r)_[A-Za-z0-9]{20,}\b/g],
  ['jwt', /\beyJ[A-Za-z0-9_-]{16,}\.eyJ[A-Za-z0-9_-]{16,}\./g],
  ['google-api-key', /\bAIza[0-9A-Za-z_-]{35}\b/g],
  ['secret-assignment', /\b(?:password|passwd|secret|api[_-]?key|access[_-]?token)\s*[:=]\s*["'][^"']{6,}["']/gi],
  // A US phone number whose exchange is not the fiction exchange 555.
  ['live-phone-number', /(?:\+?1[-. ]?)?\(?\d{3}\)?[-. ](?!555[ -.])\d{3}[-. ]\d{4}\b/g],
  // A payment card number, written as a run or in the usual four-four-four-four groups.
  // A UUID's digit groups are 12 or fewer and never spaced in this shape, which is what
  // keeps the fixture ids from reading as card numbers.
  ['card-number', /\b(?:\d{13,19}|\d{4} \d{4} \d{4}(?: \d{1,4})?)\b/g],
];

/** One email address and its host. */
const EMAIL_RE = /[A-Za-z0-9._%+-]+@([A-Za-z0-9][A-Za-z0-9.-]*)/g;

/**
 * Hosts a fixture may name.
 *
 * RFC 2606 reserves `.invalid`, `.test`, `.example` and `example.com/.net/.org` for
 * exactly this, and `fixtures.kernelworx.test` is what the Python personas use. The
 * application's own host is allowed too: the local parts written there are the fixture
 * personas, and a customer's mailbox is never on the domain the application serves.
 */
function reservedEmailHost(host: string): boolean {
  const name = host.toLowerCase().replace(/\.$/, '');
  return /\.(invalid|test|example)$/.test(name) || /^example\.(com|net|org)$/.test(name) || /(^|\.)kernelworx\.app$/.test(name);
}

/** Text fixtures only: a PNG's bytes are not prose, and scanning them invents matches. */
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

/** Every fixture file the guard owns; `.test.ts` files are excluded, they assert on bad values. */
export function fixtureFiles(): string[] {
  return FIXTURE_PATHS.flatMap(filesUnder);
}

/** Every offense in one fixture file, with the rule that caught it. */
export function fixtureOffenses(relativePath: string, source: string): Offense[] {
  const offenses: Offense[] = [];
  for (const [rule, pattern] of DETECTION_RULES) {
    for (const found of source.matchAll(pattern)) {
      offenses.push({ file: relativePath, rule, match: found[0].slice(0, 40) });
    }
  }
  for (const found of source.matchAll(EMAIL_RE)) {
    if (!reservedEmailHost(found[1])) offenses.push({ file: relativePath, rule: 'live-email-domain', match: found[0].slice(0, 40) });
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
    expect(offenses, `fixture content a real customer or a credential could come from: ${JSON.stringify(offenses)}`).toEqual([]);
  });

  test('each detector fires on a fixture that has drifted into real data (failing fixtures)', () => {
    const drifted = [
      'customerEmail: "real.customer@acme-hardware.com",',
      'phone: "303-867-5309",',
      'card: "4111 1111 1111 1111",',
      'aws_key = "AKIAIOSFODNN7EXAMPLE"',
      'password = "hunter2-fixture-secret"',,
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
    for (const value of credentials) {
      expect(fixtureOffenses('fixture.ts', value).length, value).toBeGreaterThan(0);
    }
  });

  test('synthetic fixture content stays clean (passing fixture)', () => {
    const synthetic = [
      'customerName: "Customer 007 Fixture"',
      'phone: "303-555-0142"',
      'email: "avery-fixture@example.com"',
      'address: "123 Example Ave, Aurora, CO 80010"',
    ].join('\n');
    expect(fixtureOffenses('fixture.ts', synthetic)).toEqual([]);
  });
});
