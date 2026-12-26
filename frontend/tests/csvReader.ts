
const RECORD_END_RE = /\r\n(?=(?:[^"]*"[^"]*")*[^"]*$)/;

const QUOTED_FIELD_RE = /"((?:[^"]|"")*)"(,|$)/g;

export function parseCsvText(text: string): string[][] {
  const body = text.replace(/^\uFEFF/, '');
  return body.split(RECORD_END_RE).map(parseCsvRecord);
}

export function parseCsvRecord(line: string): string[] {
  if (line === '') return [''];
  const fields = line.match(QUOTED_FIELD_RE);
  if (fields === null) return [line];
  return fields.map(unwrapField);
}

function unwrapField(field: string): string {
  return field.replace(/,$/, '').replace(/^"/, '').replace(/"$/, '').replace(/""/g, '"');
}

export function everyFieldQuoted(line: string): boolean {
  if (line === '') return true;
  const matches = line.match(QUOTED_FIELD_RE) ?? [];
  return matches.length > 0 && matches.join('') === line;
}

export function splitBlocks<R>(rows: R[]): R[][] {
  const blocks: R[][] = [];
  let current: R[] = [];
  for (const row of rows) {
    if (isEmptyRow(row)) {
      if (current.length > 0) blocks.push(current);
      current = [];
      continue;
    }
    current.push(row);
  }
  if (current.length > 0) blocks.push(current);
  return blocks;
}

function isEmptyRow(row: unknown): boolean {
  if (!Array.isArray(row)) return false;
  return row.length === 0 || row.every((cell) => cell === '' || cell === null || cell === undefined);
}
