import { existsSync, readFileSync, statSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import ts from 'typescript';
import { describe, expect, it } from 'vitest';

const SRC_DIR = resolve(process.cwd(), 'src');

const isRuntimeImport = (statement: ts.Statement): statement is ts.ImportDeclaration =>
  ts.isImportDeclaration(statement) && !statement.importClause?.isTypeOnly;

const hasRuntimeBinding = (clause: ts.ImportClause): boolean => {
  if (clause.name || !clause.namedBindings || ts.isNamespaceImport(clause.namedBindings)) return true;
  return clause.namedBindings.elements.some((element) => !element.isTypeOnly);
};

const staticSpecifiers = (file: string): string[] => {
  const sourceFile = ts.createSourceFile(file, readFileSync(file, 'utf8'), ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  return sourceFile.statements
    .filter(isRuntimeImport)
    .filter((statement) => statement.importClause === undefined || hasRuntimeBinding(statement.importClause))
    .map((statement) => (statement.moduleSpecifier as ts.StringLiteral).text);
};

const resolveLocalImport = (fromFile: string, specifier: string): string | undefined => {
  const base = resolve(dirname(fromFile), specifier);
  const candidates = [base, `${base}.ts`, `${base}.tsx`, join(base, 'index.ts'), join(base, 'index.tsx')];
  return candidates.find((candidate) => existsSync(candidate) && statSync(candidate).isFile());
};

const recordSpecifier = (
  fromFile: string,
  specifier: string,
  packages: Set<string>,
  visitedFiles: Set<string>,
  nextFiles: string[],
): void => {
  if (!specifier.startsWith('.')) {
    packages.add(specifier);
    return;
  }
  const resolved = resolveLocalImport(fromFile, specifier);
  if (resolved && !visitedFiles.has(resolved)) {
    visitedFiles.add(resolved);
    nextFiles.push(resolved);
  }
};

const collectStaticGraph = (entry: string) => {
  const files = new Set<string>([entry]);
  const packages = new Set<string>();
  let frontier = [entry];
  while (frontier.length > 0) {
    const nextFiles: string[] = [];
    for (const file of frontier) {
      for (const specifier of staticSpecifiers(file)) {
        recordSpecifier(file, specifier, packages, files, nextFiles);
      }
    }
    frontier = nextFiles;
  }
  return { files: [...files].map((file) => file.slice(SRC_DIR.length + 1)), packages };
};

describe('MFA QR bundle boundary', () => {
  it('does not statically pull qrcode into the AuthedRoutes chunk', () => {
    const graph = collectStaticGraph(resolve(SRC_DIR, 'AuthedRoutes.tsx'));

    expect(graph.packages).not.toContain('qrcode');
    expect(graph.files).not.toContain('hooks/useMfa.ts');
  });
});
