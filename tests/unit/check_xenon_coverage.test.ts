import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = fileURLToPath(new URL('.', import.meta.url));
const ROOT_DIR = join(__dirname, '..', '..');

function ciXenonStepBlock(): string {
  const ci = readFileSync(join(ROOT_DIR, '.github', 'workflows', 'ci.yml'), 'utf8');
  const start = ci.search(/^ {6}- name: Xenon \(complexity\)$/m);
  expect(start, 'CI must define a `Xenon (complexity)` step').toBeGreaterThan(-1);
  const rest = ci.slice(start);
  const nextStep = rest.slice(1).search(/^ {6}- name:/m);
  return nextStep === -1 ? rest : rest.slice(0, nextStep + 1);
}

function xenonInvocations(stepBlock: string): string[] {
  const runMatch = stepBlock.match(/^ {8}run: \|\n((?: {10}.*\n?|\n)*)/m);
  expect(runMatch, 'Xenon step must use a multi-line `run: |` block').not.toBeNull();
  const joined = runMatch![1].replace(/\\\n\s*/g, ' ');
  return joined
    .split('\n')
    .map((line) => line.trim())
    .filter((line) => line.startsWith('uv run xenon '));
}

function excludePatterns(command: string): string[] {
  const match = command.match(/--exclude[\s=]+(?:'([^']*)'|"([^"]*)"|(\S+))/);
  const raw = match?.[1] ?? match?.[2] ?? match?.[3] ?? '';
  return raw
    .split(',')
    .map((entry) => entry.trim())
    .filter((entry) => entry.length > 0);
}

function invocationForTarget(commands: string[], target: string): string | undefined {
  return commands.find((cmd) => cmd.split(/\s+/).at(-1) === target);
}

describe('xenon complexity gate coverage (WORK-753)', () => {
  const commands = xenonInvocations(ciXenonStepBlock());

  it('gates src/ at max-average A and max-absolute B without excluding payment_methods.py', () => {
    const srcCmd = invocationForTarget(commands, 'src/');
    expect(srcCmd, 'Xenon step must gate src/').toBeDefined();
    expect(srcCmd).toMatch(/--max-average\s+A\b/);
    expect(srcCmd).toMatch(/--max-absolute\s+B\b/);
    const excluded = excludePatterns(srcCmd!);
    expect(
      excluded.some((pattern) => pattern.includes('payment_methods.py')),
      `src/ xenon exclusion list must not exclude payment_methods.py (got: ${excluded.join(', ')})`,
    ).toBe(false);
  });

  it('gates scripts/ at max-average A and max-absolute B without excluding refactored scripts', () => {
    const scriptsCmd = invocationForTarget(commands, 'scripts/');
    expect(scriptsCmd, 'Xenon step must gate scripts/').toBeDefined();
    expect(scriptsCmd).toMatch(/--max-average\s+A\b/);
    expect(scriptsCmd).toMatch(/--max-absolute\s+B\b/);
    const excluded = excludePatterns(scriptsCmd!);
    for (const file of ['qa_fixture.py', 'check_comment_only_diff.py']) {
      expect(
        excluded.some((pattern) => pattern.includes(file)),
        `scripts/ xenon exclusion list must not exclude ${file} (got: ${excluded.join(', ')})`,
      ).toBe(false);
    }
  });
});
