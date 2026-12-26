
export {
  everyFieldQuoted,
  parseCsvRecord,
  parseCsvText,
  splitBlocks,
} from '../csvReader';

export interface IcsEvent {
  properties: Record<string, string>;
  values: Record<string, string>;
}

export interface IcsFile {
  properties: Record<string, string>;
  events: IcsEvent[];
  octets: number;
}

export function unfoldIcs(text: string): string[] {
  return text.replace(/\r?\n[ \t]/g, '').split(/\r?\n/);
}

const ICS_ESCAPES: Readonly<Record<string, string>> = { '\\': '\\', ';': ';', ',': ',', n: '\n' };

export function unescapeIcs(value: string): string {
  return value.replace(/\\(.)/g, (_matched, character: string) => ICS_ESCAPES[character.toLowerCase()] ?? character);
}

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

function assertOuterComponentsBalanced(lines: readonly string[]): void {
  const open: string[] = [];
  for (const line of lines) stepOuterComponent(line, open);
  if (open.length !== 0) throw new Error(`malformed .ics: ${open[open.length - 1]} with no matching END`);
}

function stepOuterComponent(line: string, open: string[]): void {
  const boundary = componentName(line);
  if (boundary === null || boundary.name === 'VEVENT') return;
  if (boundary.kind === 'BEGIN') {
    open.push(boundary.name);
    return;
  }
  if (open.pop() !== boundary.name) throw new Error(`malformed .ics: ${line} with no matching BEGIN`);
}

function propertyMap(lines: readonly string[]): Record<string, string> {
  const properties: Record<string, string> = {};
  for (const line of lines) {
    const separator = line.indexOf(':');
    if (separator < 1) continue;
    properties[line.slice(0, separator).split(';')[0].toUpperCase()] = line.slice(separator + 1);
  }
  return properties;
}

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

function ownEventLines(block: readonly string[]): string[] {
  const kept: string[] = [];
  const open: OpenComponent[] = [];
  for (const line of block) stepEventLine(line, kept, open);
  if (open.length !== 0) throw new Error(`malformed .ics: ${open[open.length - 1].line} with no matching END`);
  return kept;
}

interface OpenComponent {
  name: string;
  line: string;
}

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

export type WorkbookCell = string | number | boolean | null;

export function parsePrintHtml(html: string): Document {
  return new DOMParser().parseFromString(html, 'text/html');
}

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
