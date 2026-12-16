/**
 * Readers for the artifacts the browser writes (delivery checklist §7.4.7, §7.5.3).
 *
 * §7.5.3 refuses a report test that asserts a button was pressed: the claim is about
 * the file, so the suite has to read the file the way the user's application does.
 * One reader per format, shared by every suite, so "what a CSV row is" cannot differ
 * between the CSV suite and the XLSX parity suite — the same reason the loaders and
 * assemblers are shared.
 *
 * Each reader is deliberately unforgiving in the one way that matters: it reads what
 * is there, and a fold it does not unfold or a quote it does not un-double shows up as
 * a failed assertion in the suite that hit it, rather than being quietly forgiven.
 */

export {
  everyFieldQuoted,
  parseCsvRecord,
  parseCsvText,
  splitBlocks,
} from '../csvReader';

/** One calendar entry, with its property values still escaped the way the file carries them. */
export interface IcsEvent {
  /** Every `NAME:VALUE` line of the entry; a repeated name keeps the last one. */
  properties: Record<string, string>;
  /** The same values with RFC 5545 text escaping undone, which is what a calendar app shows. */
  values: Record<string, string>;
}

/** A parsed calendar: the calendar-level properties and the `VEVENT` entries in file order. */
export interface IcsFile {
  properties: Record<string, string>;
  events: IcsEvent[];
  /** The file's length in octets, which is what the 64 KiB ceiling is measured against. */
  octets: number;
}

/**
 * RFC 5545 folds a long property value with a line break followed by one space or tab.
 *
 * The fold is undone before the split, and for both line-break forms: a committed
 * fixture can reach the reader carrying LF alone, and a continuation left standing as
 * its own line has no `:` in it, so the reader would drop it and hand the suite a value
 * the writer never produced.
 */
export function unfoldIcs(text: string): string[] {
  return text.replace(/\r?\n[ \t]/g, '').split(/\r?\n/);
}

/** The RFC 5545 text escapes, in lower case because `\N` means the same as `\n`. */
const ICS_ESCAPES: Readonly<Record<string, string>> = { '\\': '\\', ';': ';', ',': ',', n: '\n' };

/** Undo the RFC 5545 text escaping a property value carries. */
export function unescapeIcs(value: string): string {
  return value.replace(/\\(.)/g, (_matched, character: string) => ICS_ESCAPES[character.toLowerCase()] ?? character);
}

/** Parse a whole `.ics` file into its calendar properties and its `VEVENT` blocks. */
export function parseIcs(text: string): IcsFile {
  const lines = unfoldIcs(text);
  const { head, events: blocks } = splitCalendar(lines);
  assertOuterComponentsBalanced(lines);
  const events = blocks.map((block) => {
    const properties = propertyMap(block);
    return { properties, values: valuesOf(properties) };
  });
  return { properties: propertyMap(head), events, octets: new TextEncoder().encode(text).length };
}

/**
 * The calendar's own components have to close.
 *
 * Each entry is balanced when it is read, and the writer always wraps the file in
 * `BEGIN:VCALENDAR` … `END:VCALENDAR`, so a capture cut off after the last entry would
 * otherwise parse as a shorter but well-formed calendar — the same silent truncation the
 * per-entry checks refuse.
 */
function assertOuterComponentsBalanced(lines: readonly string[]): void {
  const open: string[] = [];
  for (const line of lines) stepOuterComponent(line, open);
  if (open.length !== 0) throw new Error(`malformed .ics: ${open[open.length - 1]} with no matching END`);
}

/** One line outside an entry: `VEVENT` itself is balanced where the entry is read. */
function stepOuterComponent(line: string, open: string[]): void {
  const boundary = componentName(line);
  if (boundary === null || boundary.name === 'VEVENT') return;
  if (boundary.kind === 'BEGIN') {
    open.push(boundary.name);
    return;
  }
  if (open.pop() !== boundary.name) throw new Error(`malformed .ics: ${line} with no matching BEGIN`);
}

/** The `NAME:VALUE` lines of one region, with a repeated name keeping the last value. */
function propertyMap(lines: readonly string[]): Record<string, string> {
  const properties: Record<string, string> = {};
  for (const line of lines) {
    const separator = line.indexOf(':');
    if (separator < 1) continue;
    properties[line.slice(0, separator).split(';')[0].toUpperCase()] = line.slice(separator + 1);
  }
  return properties;
}

/**
 * The calendar-level lines and each `BEGIN:VEVENT` … `END:VEVENT` region, in file order.
 *
 * A calendar app reads one entry at a time, and the entry — not the file — is what the
 * UID identifies, so this split is the parser's most important decision. A `BEGIN:VEVENT`
 * with no matching end is refused rather than skipped: a truncated capture would
 * otherwise parse as a smaller, well-formed calendar, which is the failure this reader
 * exists to surface.
 */
function splitCalendar(lines: readonly string[]): { head: string[]; events: string[][] } {
  const head: string[] = [];
  const events: string[][] = [];
  let cursor = 0;
  while (cursor < lines.length) {
    if (!isEventStart(lines[cursor])) {
      head.push(lines[cursor]);
      cursor += 1;
      continue;
    }
    const end = findEventEnd(lines, cursor + 1);
    if (end < 0) throw new Error('truncated .ics: BEGIN:VEVENT with no END:VEVENT');
    events.push(ownEventLines(lines.slice(cursor + 1, end)));
    cursor = end + 1;
  }
  return { head, events };
}

/**
 * The component boundary of a line, or `null` when the line is a property.
 *
 * RFC 5545 §3.1 makes component and property names case-insensitive, so `begin:valarm`
 * is the same boundary as `BEGIN:VALARM`. The name is upper-cased once here so every
 * comparison downstream is on equal footing; a reader that matched only the upper-case
 * spelling would let the nested component's properties overwrite the event's. A
 * boundary with no name is refused rather than paired with itself, which would
 * swallow everything between a bare `BEGIN:` and a bare `END:`.
 */
function componentName(line: string): { kind: 'BEGIN' | 'END'; name: string } | null {
  const matched = /^(BEGIN|END):(\S*)/i.exec(line);
  if (matched === null) return null;
  if (matched[2] === '') throw new Error(`malformed .ics: ${line} with no component name`);
  return { kind: matched[1].toUpperCase() as 'BEGIN' | 'END', name: matched[2].toUpperCase() };
}

function isEventStart(line: string): boolean {
  const boundary = componentName(line);
  return boundary !== null && boundary.kind === 'BEGIN' && boundary.name === 'VEVENT';
}

function findEventEnd(lines: readonly string[], from: number): number {
  for (let index = from; index < lines.length; index += 1) {
    const boundary = componentName(lines[index]);
    if (boundary !== null && boundary.kind === 'END' && boundary.name === 'VEVENT') return index;
  }
  return -1;
}

/**
 * The `VEVENT`'s own lines, with any nested component left to itself.
 *
 * A `VALARM` inside an entry carries its own `TRIGGER` and `DESCRIPTION`; read as entry
 * properties they overwrite the event's own values, because a property map keeps the
 * last write. An unbalanced pair is refused rather than survived: a stray `END:`, a
 * `BEGIN:` whose `END:` is missing, or a pair naming different components would
 * otherwise shave the properties after it off and hand the suite a partial event that
 * looks well formed.
 */
function ownEventLines(block: readonly string[]): string[] {
  const kept: string[] = [];
  const open: OpenComponent[] = [];
  for (const line of block) stepEventLine(line, kept, open);
  if (open.length !== 0) throw new Error(`malformed .ics: ${open[open.length - 1].line} with no matching END`);
  return kept;
}

/** An open component: its upper-cased name for comparison, and the line as written. */
interface OpenComponent {
  name: string;
  line: string;
}

/**
 * One line of a `VEVENT`: a component boundary opens or closes a nesting level, and a
 * property counts only while the entry itself is the open component.
 *
 * Boundaries and names are matched case-insensitively, per RFC 5545 §3.1; a pair naming
 * different components is still a malformed capture rather than a nesting level. Error
 * messages quote the line as the file wrote it, so a mixed-case fixture names a line
 * that is actually in it.
 */
function stepEventLine(line: string, kept: string[], open: OpenComponent[]): void {
  const boundary = componentName(line);
  if (boundary === null) {
    if (open.length === 0) kept.push(line);
    return;
  }
  if (boundary.kind === 'BEGIN') {
    open.push({ name: boundary.name, line });
    return;
  }
  closeComponent(open, boundary.name, line);
}

function closeComponent(open: OpenComponent[], name: string, line: string): void {
  if (open.pop()?.name !== name) {
    throw new Error(`malformed .ics: ${line} with no matching BEGIN inside VEVENT`);
  }
}

function valuesOf(properties: Record<string, string>): Record<string, string> {
  const values: Record<string, string> = {};
  for (const [name, value] of Object.entries(properties)) values[name] = unescapeIcs(value);
  return values;
}

/** A workbook cell as the file stores it: text stays text, a number stays a number. */
export type WorkbookCell = string | number | boolean | null;

/** Parse a print sheet the way a browser renders it, so the suite can query its DOM. */
export function parsePrintHtml(html: string): Document {
  return new DOMParser().parseFromString(html, 'text/html');
}

/**
 * The rows of a workbook, exactly as the file stores them.
 *
 * `xlsx` is loaded dynamically here for the same reason the writer loads it
 * dynamically: a suite that never asks for a workbook should not pay for it, and the
 * bundle check in `reportXlsx.test.ts` asserts the shipped code keeps that true.
 *
 * A cell keeps its type. Flattening everything to text makes a money cell that shipped
 * as the string `"1000"` indistinguishable from one that shipped as the number 1000, and
 * a parity suite that then calls `Number()` on it can never fail for the wrong type —
 * which is the whole point of comparing a workbook against a CSV.
 */
export async function parseWorkbookRows(bytes: ArrayBuffer): Promise<WorkbookCell[][]> {
  const XLSX = await import('xlsx');
  const workbook = XLSX.read(new Uint8Array(bytes), { type: 'array' });
  const first = workbook.SheetNames[0];
  if (first === undefined) return [];
  const sheet = workbook.Sheets[first];
  if (sheet === undefined) return [];
  const rows = XLSX.utils.sheet_to_json<unknown[]>(sheet, { header: 1, raw: true, defval: '' });
  return rows.map((row) => row.map((cell) => (cell === undefined ? '' : (cell as WorkbookCell))));
}
