/**
 * A minimal RFC 4180 reader for the files this application writes.
 *
 * Two writers must reconcile on bytes, not on intentions, so the CSV suite and
 * the XLSX suite parse the same text with the same reader: a field boundary the
 * CSV gets wrong shows up in both suites.
 *
 * It relies on one invariant of the writer — every field is quoted — and that
 * invariant is itself asserted in `reportCsv.test.ts`, so the reader is not
 * quietly forgiving something the writer got wrong.
 */

/** A record ends at a CRLF with an even number of quotes after it. */
const RECORD_END_RE = /\r\n(?=(?:[^"]*"[^"]*")*[^"]*$)/;

/** One quoted field, plus the separator or end of record that followed it. */
const QUOTED_FIELD_RE = /"((?:[^"]|"")*)"(,|$)/g;

/** Parse CSV text into rows of field text, with the byte-order mark removed. */
export function parseCsvText(text: string): string[][] {
  const body = text.replace(/^\uFEFF/, '');
  return body.split(RECORD_END_RE).map(parseCsvRecord);
}

/** Split one record into its fields, un-doubling the quotes RFC 4180 escapes. */
export function parseCsvRecord(line: string): string[] {
  if (line === '') return [''];
  const fields = line.match(QUOTED_FIELD_RE);
  if (fields === null) return [line];
  return fields.map(unwrapField);
}

/** One `"..."` field back into the text it carries. */
function unwrapField(field: string): string {
  return field.replace(/,$/, '').replace(/^"/, '').replace(/"$/, '').replace(/""/g, '"');
}

/**
 * Every field of the record is quoted — the writer's own guarantee.
 *
 * Counting comma splits would call a correct row wrong the moment a field carries a
 * comma, which is exactly the case the quoting exists for. The match list carries each
 * field plus the separator that followed it, so the check is that those matches cover
 * the line and leave nothing outside them.
 */
export function everyFieldQuoted(line: string): boolean {
  if (line === '') return true;
  const matches = line.match(QUOTED_FIELD_RE) ?? [];
  return matches.length > 0 && matches.join('') === line;
}

/**
 * The blocks a report file is made of: header block, table block, totals block,
 * separated by the blank line (or blank sheet row) between them.
 */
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

/** A row with nothing in it — an empty CSV line or an empty sheet row. */
function isEmptyRow(row: unknown): boolean {
  if (!Array.isArray(row)) return false;
  return row.length === 0 || row.every((cell) => cell === '' || cell === null || cell === undefined);
}
