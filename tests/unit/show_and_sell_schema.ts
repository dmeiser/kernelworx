import { readFileSync } from "fs";
import { join } from "path";
import { fileURLToPath } from "url";

const __dirname = fileURLToPath(new URL(".", import.meta.url));

export const SCHEMA_PATH = join(__dirname, "..", "..", "tofu", "application", "schema", "schema.graphql");

export const API_KEY = "aws_api_key";
export const COGNITO = "aws_cognito_user_pools";

export interface Definition {
  kind: string;
  name: string;
  directives: string[];
  body: string;
}

export interface Field {
  name: string;
  directives: string[];
  text: string;
}

function blank(match: string): string {
  return match.replace(/[^\n]/g, " ");
}

export function codeOnly(source: string): string {
  return source.replace(/"""[\s\S]*?"""/g, blank).replace(/#[^\n]*/g, "");
}

export function loadSchema(): string {
  return readFileSync(SCHEMA_PATH, "utf8");
}

export function loadCodeOnlySchema(): string {
  return codeOnly(loadSchema());
}

export function parseDefinitions(source: string): Definition[] {
  const definitions: Definition[] = [];
  const header = /^(?:extend\s+)?(type|input|enum|interface)\s+(\w+)([^\n]*)$/gm;
  for (const match of source.matchAll(header)) {
    const [, kind, name, rest] = match;
    const start = (match.index ?? 0) + match[0].length;
    const close = source.indexOf("\n}", start);
    if (close === -1) {
      throw new Error(`unterminated ${kind} ${name} in schema.graphql`);
    }
    definitions.push({
      kind,
      name,
      directives: [...rest.matchAll(/@(\w+)/g)].map((m) => m[1]),
      body: source.slice(start, close),
    });
  }
  return definitions;
}

export function parseFields(body: string): Field[] {
  const fields: Field[] = [];
  const starts: { name: string; index: number }[] = [];
  let depth = 0;
  let cursor = 0;
  for (const line of body.split("\n")) {
    const lineStart = cursor;
    cursor += line.length + 1;
    if (depth === 0) {
      const match = line.match(/^[ \t]*([A-Za-z]\w*)(?=[(:])/);
      if (match) {
        starts.push({ name: match[1], index: lineStart + (match.index ?? 0) });
      }
    }
    for (const ch of line) {
      if (ch === "(") depth += 1;
      else if (ch === ")") depth = Math.max(0, depth - 1);
    }
  }
  starts.forEach((entry, i) => {
    const end = i + 1 < starts.length ? starts[i + 1].index : body.length;
    const text = body.slice(entry.index, end);
    fields.push({
      name: entry.name,
      directives: [...text.matchAll(/@(\w+)/g)].map((m) => m[1]),
      text,
    });
  });
  return fields;
}

export function returnTypeName(entry: string): string | null {
  const tail = entry.match(/\):\s*([\w![\]]+)/) ?? entry.match(/^[ \t]*[A-Za-z]\w*:\s*([\w![\]]+)/m);
  if (!tail) {
    return null;
  }
  return tail[1].replace(/[![\]]/g, "");
}

export function parseDefinitionsByKind(source: string, kind: string): Definition[] {
  return parseDefinitions(source).filter((d) => d.kind === kind);
}

export function allFields(source: string): { owner: string; kind: string; field: Field }[] {
  return parseDefinitions(source).flatMap((d) =>
    parseFields(d.body).map((field) => ({ owner: d.name, kind: d.kind, field })),
  );
}

export function rootFields(source: string): Field[] {
  return parseDefinitions(source)
    .filter((d) => d.name === "Query" || d.name === "Mutation")
    .flatMap((d) => parseFields(d.body));
}

export function rootFieldsByName(source: string, rootName: "Query" | "Mutation"): Field[] {
  return parseDefinitions(source)
    .filter((d) => d.name === rootName)
    .flatMap((d) => parseFields(d.body));
}

export function urlFields(source: string): { owner: string; field: Field }[] {
  return allFields(source).filter((entry) => (returnTypeName(entry.field.text) ?? "") === "AWSURL");
}
