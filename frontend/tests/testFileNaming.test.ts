import { readdirSync, statSync } from 'node:fs';
import { dirname, join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

const TESTS_DIR = dirname(fileURLToPath(import.meta.url));
const STAGE_TEST_FILE_RE = /^stage\d+.*\.(test|spec)\.[cm]?[jt]sx?$/i;

function collectFiles(dir: string): string[] {
  const files: string[] = [];
  for (const entry of readdirSync(dir)) {
    const fullPath = join(dir, entry);
    if (statSync(fullPath).isDirectory()) {
      files.push(...collectFiles(fullPath));
    } else {
      files.push(fullPath);
    }
  }
  return files;
}

describe('frontend test file naming', () => {
  it('uses domain-contract names instead of ephemeral delivery-stage prefixes', () => {
    const offenders = collectFiles(TESTS_DIR)
      .map((fullPath) => relative(TESTS_DIR, fullPath))
      .filter((relPath) => {
        const fileName = relPath.split(/[/\\]/).pop() ?? relPath;
        return STAGE_TEST_FILE_RE.test(fileName);
      })
      .sort();

    expect(offenders).toEqual([]);
  });
});
