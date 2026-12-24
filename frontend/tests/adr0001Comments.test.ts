import { readFileSync, readdirSync } from 'node:fs';
import { join, relative } from 'node:path';
import * as ts from 'typescript';

const FRONTEND_ROOT = process.cwd();
const SCAN_ROOTS = [join(FRONTEND_ROOT, 'src'), join(FRONTEND_ROOT, 'tests')];
const GENERATED_FILE = 'src/types/graphql-generated.ts';

const DIRECTIVE_PATTERN =
  /eslint-disable|eslint-enable|@ts-expect-error|@ts-ignore|@ts-nocheck|\/\/\/\s*<reference|v8 ignore|c8 ignore|istanbul ignore|@vite-ignore|prettier-ignore|cspell:|#!|@__PURE__|#__PURE__/;
const BANNER_PATTERN = /={4,}|-{4,}/;
const LABEL_PATTERN = /delivery\s+checklist|checklist\s*§|\bstage\s*\d|\bwave\s*\d|this\s+wave|§\s*\d/i;
// ADR-0001 disallows factory/tracker vocabulary in comments (lane names, agent names,
// status labels, pipeline-state narration). Applied to JSX block comments too.
const TRACKER_VOCAB_PATTERN =
  /\blane\b|\bagent\b|\bsquad\b|\bdev-dispatcher\b|\bdev-pi-helium\b|\bthis\s+wave\b|\bship\s+gate\b|\bin\s+progress\b|\bcode_review\b|\bqa\b|\bmaintainer\b/i;

interface SourceComment {
  file: string;
  line: number;
  text: string;
}

function scriptKindFor(file: string): ts.ScriptKind {
  return file.endsWith('.tsx') ? ts.ScriptKind.TSX : ts.ScriptKind.TS;
}

function listOrEmpty(list: ts.CommentRange[] | undefined): ts.CommentRange[] {
  return list ? list : [];
}

function collectComments(text: string, file: string): { pos: number; end: number; text: string }[] {
  const sf = ts.createSourceFile(file, text, ts.ScriptTarget.Latest, true, scriptKindFor(file));
  const byPos = new Map<number, { pos: number; end: number; text: string }>();
  const record = (r: ts.CommentRange) => {
    const raw = text.slice(r.pos, r.end);
    if (!DIRECTIVE_PATTERN.test(raw)) byPos.set(r.pos, { pos: r.pos, end: r.end, text: raw });
  };
  const visit = (n: ts.Node) => {
    listOrEmpty(ts.getLeadingCommentRanges(text, n.pos)).forEach(record);
    listOrEmpty(ts.getTrailingCommentRanges(text, n.end)).forEach(record);
    n.getChildren(sf).forEach(visit);
  };
  visit(sf);
  return [...byPos.values()].sort((a, b) => a.pos - b.pos);
}

function walkSourceFiles(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const full = join(dir, entry.name);
    if (entry.isDirectory()) return walkSourceFiles(full);
    return /\.(ts|tsx)$/.test(entry.name) ? [full] : [];
  });
}

function allSourceFiles(): string[] {
  return SCAN_ROOTS.flatMap(walkSourceFiles).filter((file) => relative(FRONTEND_ROOT, file) !== GENERATED_FILE);
}

function nonDirectiveComments(): SourceComment[] {
  return allSourceFiles().flatMap((file) => {
    const text = readFileSync(file, 'utf8');
    return collectComments(text, file).map((c) => ({
      file: relative(FRONTEND_ROOT, file),
      line: text.slice(0, c.pos).split('\n').length,
      text: c.text,
    }));
  });
}

// ADR-0001 is a content rule, not a form rule: a JSX block comment is allowed when it
// records a genuine safety/workaround invariant and disallowed when it carries
// disallowed content (banners, stage/wave labels, factory/tracker vocabulary). We flag
// only the disallowed content, so a 1-2 line why-comment such as the PaymentMethodChoice
// crossOrigin/referrerPolicy security note stays permitted.
function carriesDisallowedJsxContent(text: string): boolean {
  return BANNER_PATTERN.test(text) || LABEL_PATTERN.test(text) || TRACKER_VOCAB_PATTERN.test(text);
}

function jsxComments(): SourceComment[] {
  return allSourceFiles()
    .filter((file) => file.endsWith('.tsx'))
    .flatMap((file) => {
      const lines = readFileSync(file, 'utf8').split('\n');
      return lines.flatMap((line, index) => {
        if (!/\{\/\*/.test(line) || DIRECTIVE_PATTERN.test(line)) return [];
        const text = line.trim();
        return carriesDisallowedJsxContent(text)
          ? [{ file: relative(FRONTEND_ROOT, file), line: index + 1, text }]
          : [];
      });
    });
}

describe('ADR-0001 frontend comment hygiene', () => {
  const comments = nonDirectiveComments();

  it('contains no JSDoc blocks in non-generated frontend source and tests', () => {
    const jsdoc = comments.filter((c) => c.text.startsWith('/**')).map((c) => `${c.file}:${c.line}`);
    expect(jsdoc).toEqual([]);
  });

  it('contains no section banners or decorative dividers in comments', () => {
    const banners = comments.filter((c) => BANNER_PATTERN.test(c.text)).map((c) => `${c.file}:${c.line}`);
    expect(banners).toEqual([]);
  });

  it('contains no checklist, section-reference, stage, or wave labels in comments', () => {
    const labelled = comments.filter((c) => LABEL_PATTERN.test(c.text)).map((c) => `${c.file}:${c.line}: ${c.text}`);
    expect(labelled).toEqual([]);
  });

  it('contains no JSX block comments carrying ADR-0001-disallowed content', () => {
    const found = jsxComments().map((c) => `${c.file}:${c.line}: ${c.text}`);
    expect(found).toEqual([]);
  });

  it('uses no factory lane labels in the stage7 access and cleanup test fixtures', () => {
    const source = readFileSync(join(FRONTEND_ROOT, 'tests/stage7AccessAndCleanup.test.tsx'), 'utf8');
    expect(source).not.toMatch(/lane/i);
  });
});
